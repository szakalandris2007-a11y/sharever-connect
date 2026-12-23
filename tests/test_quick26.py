"""quick26: a stored Mod Doctor answer says so and can be checked again; Mod settings and Download on lists that
aren't his; New world takes mods from one list and settings from another; the short "New world" sheet; and New
world's Mod settings card counts only what is set, for mods that are in the world, with ways back to the game's
defaults. Against the local fakes only: nothing reaches the network and no dialog blocks."""

import tempfile
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from sharever_connect import ark_profiles as profiles
from sharever_connect import mods_ai, mods_api, social
from sharever_connect.components import Dialog
from sharever_connect.mods_api import DoctorResult, ModEntry, ModsError, Settings
from sharever_connect.views import create_world, mod_picker, mods_dialogs, mods_doctor, mods_list_settings
from sharever_connect.views import profiles_view, quick_world
from sharever_connect.views.common import NEW_WORLD
from sharever_connect.views.create_world import request_body
from tests import test_build26_mods as b26
from tests.fake_mods_server import FakeModsServer
from tests.test_create_world import NEW_ID, FakeSocial, Harness
from tests.test_get_all_ready import Case as GetAllCase
from tests.test_mods_doctor import PRIMAL, S_PLUS, STORAGE, DoctorTestCase
from tests.test_mods_page import SPYGLASS
from tests.test_profiles_view import sample_zip

APP = QApplication.instance() or QApplication([])
TELEPORTERS = ModEntry("889745138", "Awesome Teleporters!")
PROFILE_INI = "[ServerSettings]\nXPMultiplier=3.0\n\n[AwesomeTeleporters]\nTeleportCooldown=30\nAllowFindDinos=1\n"
RATES_INI = "[ServerSettings]\nTamingSpeedMultiplier=5.0\n"


# Part A: Mod Doctor's stored answers ------------------------------------------------------------------------
def doctor_doc(**extra):
    doc = {"checkedAt": "2026-12-23T12:30:00Z", "ai": "cached", "aiReason": None, "label": "no_known_issues",
           "summary": None, "findings": [], "mods": [], "left": 7}
    doc.update(extra)
    return doc


def api_answering(doc):
    api = mods_api.ModsApi(lambda *args, **kwargs: {})
    api.sent = []
    api._post = lambda path, body, *args, **kwargs: api.sent.append((path, body)) or doc
    return api


class DoctorWire(unittest.TestCase):
    def test_from_cache_is_read_only_as_a_real_boolean(self):
        self.assertIs(api_answering(doctor_doc(fromCache=True)).doctor([PRIMAL]).from_cache, True)
        self.assertIs(api_answering(doctor_doc(fromCache=False)).doctor([PRIMAL]).from_cache, False)
        self.assertIsNone(api_answering(doctor_doc()).doctor([PRIMAL]).from_cache, "an older server")
        for odd in (1, 0, "true", "yes", None, [], {"is": True}):
            self.assertIsNone(api_answering(doctor_doc(fromCache=odd)).doctor([PRIMAL]).from_cache, odd)

    def test_older_code_still_builds_a_result_without_it(self):
        self.assertIsNone(DoctorResult("", "skipped", None, "unknown", None, (), (), None).from_cache)

    def test_fresh_is_sent_only_when_asked_for_and_only_with_ai(self):
        api = api_answering(doctor_doc())
        api.doctor([PRIMAL])
        api.doctor([PRIMAL], fresh=True)
        api.doctor([PRIMAL], ai=False, fresh=True)
        self.assertEqual(["fresh" in body for _path, body in api.sent], [False, True, False])
        self.assertIs(api.sent[1][1]["fresh"], True)

    def test_the_request_schema_takes_fresh_as_a_boolean_only(self):
        body = {"gameId": mods_api.GAME, "mods": [PRIMAL.to_json()], "ai": True, "deep": False}
        self.assertTrue(mods_api.valid_request("mods/doctor", dict(body, fresh=True)))
        self.assertTrue(mods_api.valid_request("mods/doctor", dict(body, fresh=False)))
        self.assertTrue(mods_api.valid_request("mods/doctor", body), "optional")
        for odd in ("true", 1, None, [True]):
            self.assertFalse(mods_api.valid_request("mods/doctor", dict(body, fresh=odd)), odd)


class DoctorFake(unittest.TestCase):
    """The fake mirrors web bd1345c: a stored answer comes back "cached" and free, ``fresh`` runs it again."""

    def setUp(self):
        self.server = FakeModsServer()
        self.server.doctor_stored = True
        self.api = mods_api.ModsApi(self.server.post)

    def test_the_same_ask_gets_the_stored_answer_with_the_time_it_ran(self):
        first = self.api.doctor([PRIMAL, S_PLUS])
        self.assertEqual((first.ai, first.from_cache, first.left), ("used", False, 19))
        ran = dict(first.checks)["quick"]
        again = self.api.doctor([PRIMAL, S_PLUS])
        self.assertEqual((again.ai, again.from_cache, again.left), ("cached", True, 19))
        self.assertEqual(dict(again.checks)["quick"], ran, "when the AI really ran")
        self.assertNotEqual(again.checked_at, ran, "checkedAt is the reply's time")
        self.assertEqual(self.server.used["doctor"], 1, "a stored answer uses nothing")

    def test_fresh_skips_the_stored_answer_and_uses_a_check(self):
        self.api.doctor([PRIMAL])
        fresh = self.api.doctor([PRIMAL], fresh=True)
        self.assertEqual((fresh.ai, fresh.from_cache, fresh.left), ("used", False, 18))
        self.assertEqual(self.server.used["doctor"], 2)

    def test_other_mods_or_the_deep_check_have_their_own_answer(self):
        self.api.doctor([PRIMAL])
        self.assertEqual(self.api.doctor([S_PLUS]).ai, "used")
        self.assertEqual(self.api.doctor([PRIMAL], deep=True).ai, "used")
        self.assertEqual(self.api.doctor([PRIMAL], deep=True).ai, "cached")

    def test_a_rules_check_is_never_stored(self):
        self.api.doctor([PRIMAL], ai=False)
        self.assertEqual(self.api.doctor([PRIMAL], ai=False).ai, "skipped")

    def test_fresh_is_refused_when_it_isnt_a_boolean_or_the_server_is_older(self):
        body = {"gameId": mods_api.GAME, "mods": [PRIMAL.to_json()], "ai": True, "fresh": "yes"}
        with self.assertRaises(ModsError) as refused:
            self.server.post("mods/doctor", body, mods_api.REPLY_LIMIT)
        self.assertEqual(refused.exception.code, "invalid_request")
        self.server.doctor_stored = False
        with self.assertRaises(ModsError) as refused:
            self.api.doctor([PRIMAL], fresh=True)
        self.assertEqual(refused.exception.code, "invalid_request")
        self.assertIsNone(self.api.doctor([PRIMAL]).from_cache, "an older server sends no fromCache")


class DoctorSaved(DoctorTestCase):
    def stored(self):
        self.server.doctor_stored = True
        panel = self.doctor()
        panel.ai_button.click()
        return panel

    def shown(self, panel, widget):
        return widget.isVisibleTo(panel)

    def test_a_fresh_answer_has_no_saved_line(self):
        panel = self.stored()
        self.assertFalse(panel.saved)
        self.assertTrue(panel.saved_row.isHidden())
        self.assertIn("AI checked", panel.meta.text())

    def test_a_stored_answer_says_saved_result_with_the_time_the_ai_ran(self):
        panel = self.stored()
        ran = dict(panel.result.checks)["quick"]
        panel.ai_button.click()
        self.assertEqual(panel.result.ai, "cached")
        self.assertTrue(panel.saved)
        self.assertFalse(panel.saved_row.isHidden())
        self.assertEqual(panel.saved_line.text(), f"Saved result · checked {mods_ai.ago(ran)}")
        self.assertNotIn("AI checked", panel.meta.text(), "said once, as a saved result")
        self.assertNotEqual(panel.ai_at, panel.result.checked_at, "never the reply's time")
        self.assertEqual(self.server.used["doctor"], 1)

    def test_check_again_says_its_cost_and_sends_fresh(self):
        panel = self.stored()
        panel.ai_button.click()
        again = panel.again
        self.assertEqual(again.text(), "Check again")
        self.assertFalse(again.icon().isNull(), "an icon with its word")
        self.assertEqual(again.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(panel.again_cost.text(), "Uses 1 of today’s AI checks · 19 left")
        again.click()
        calls = self.doctor_calls()
        self.assertEqual([call.get("fresh") for call in calls], [None, None, None, True])
        self.assertEqual((calls[-1]["ai"], calls[-1]["deep"]), (True, False), "the same check")
        self.assertEqual(self.server.used["doctor"], 2)
        self.assertEqual(panel.result.ai, "used")
        self.assertTrue(panel.saved_row.isHidden(), "a new answer isn't a saved one")
        self.assertEqual(panel.left.text(), "18 AI checks left today")

    def test_a_stored_deep_check_is_checked_again_as_a_deep_check(self):
        self.server.doctor_stored = True
        panel = self.doctor()
        with mock.patch.object(mods_doctor.DeepDialog, "exec", return_value=Dialog.DialogCode.Accepted):
            panel.deep_button.click()
            panel.deep_button.click()
        self.assertTrue(panel.saved)
        self.assertEqual(panel.again_cost.text(), "Uses 1 of today’s deep checks · 2 left")
        panel.again.click()
        self.assertEqual((self.doctor_calls()[-1]["deep"], self.doctor_calls()[-1]["fresh"]), (True, True))
        self.assertEqual(self.server.used["deep"], 2)

    def test_with_no_checks_left_check_again_is_off_and_says_why(self):
        panel = self.stored()
        panel.ai_button.click()
        self.allowance.note("ai", 0)
        panel.render()
        self.assertFalse(panel.again.isEnabled())
        self.assertIn("No AI checks left today", panel.again_cost.text())
        self.assertFalse(panel.check_again())
        self.assertEqual(len(self.doctor_calls()), 3, "nothing was sent")

    def test_before_the_app_knows_what_is_left_it_only_says_the_cost(self):
        panel = self.doctor()
        panel.saved, panel.ai_at = True, "2026-12-23T11:00:00Z"
        panel.render()
        self.assertEqual(panel.again_cost.text(), "Uses 1 of today’s AI checks")

    def answer(self, panel, **extra):
        """One AI answer as an older or odd server would send it."""
        result = api_answering(doctor_doc(**extra)).doctor(panel.mods)
        panel.answered(tuple(panel.mods), True, False, result, None)
        return result

    def test_an_older_server_keeps_todays_words_and_uses_the_checks_time(self):
        # review26b: the answers here are ones the AI gave now (ai "used"). An older server's "cached" answer is
        # a saved result and never shows the reply's time (tests/test_review26b.py, DoctorSavedTimes).
        panel = self.doctor()
        self.answer(panel, ai="used", checks={"quick": "2026-12-23T09:00:00Z"})
        self.assertFalse(panel.saved)
        self.assertTrue(panel.saved_row.isHidden())
        self.assertEqual(panel.ai_at, "2026-12-23T09:00:00Z", "checks.quick, not checkedAt")
        self.assertIn(f"AI checked {mods_ai.ago('2026-12-23T09:00:00Z')}", panel.meta.text())
        self.answer(panel, ai="used")
        self.assertEqual(panel.ai_at, "2026-12-23T12:30:00Z", "no checks at all: as it was before them")

    def test_the_deep_time_wins_for_a_deep_answer_and_quick_is_the_fallback(self):
        panel = self.doctor()
        checks = {"quick": "2026-12-23T09:00:00Z", "deep": "2026-12-23T10:00:00Z"}
        result = api_answering(doctor_doc(fromCache=True, checks=checks)).doctor(panel.mods, deep=True)
        panel.answered(tuple(panel.mods), True, True, result, None)
        self.assertEqual(panel.ai_at, "2026-12-23T10:00:00Z")
        self.assertEqual(panel.saved_line.text(), f"Saved result · checked {mods_ai.ago('2026-12-23T10:00:00Z')}")
        result = api_answering(doctor_doc(fromCache=True, checks={"quick": "2026-12-23T09:00:00Z"})).doctor(
            panel.mods, deep=True)
        panel.answered(tuple(panel.mods), True, True, result, None)
        self.assertEqual(panel.ai_at, "2026-12-23T09:00:00Z")

    def test_a_stored_answer_without_a_time_never_shows_the_replys_time(self):
        panel = self.doctor()
        self.answer(panel, fromCache=True)
        self.assertTrue(panel.saved)
        self.assertEqual(panel.ai_at, "")
        self.assertEqual(panel.saved_line.text(), "Saved result")
        self.assertNotIn("AI checked", panel.meta.text())

    def test_from_cache_false_is_an_ordinary_answer(self):
        panel = self.doctor()
        self.answer(panel, ai="used", fromCache=False, checks={"quick": "2026-12-23T12:29:00Z"})
        self.assertFalse(panel.saved)
        self.assertIn("AI checked", panel.meta.text())


# B1: Mod settings and Download on lists that aren't his ------------------------------------------------------
class OtherPeoplesLists(GetAllCase):
    def accepting(self, change=None):
        def run(dialog):
            self.dialogs.append(dialog)
            if change is not None and isinstance(dialog, profiles_view.ModFieldsDialog):
                change(dialog)
            return Dialog.DialogCode.Accepted
        self.fake_exec = run

    def theirs(self, kind="mods", mods=(S_PLUS, PRIMAL, TELEPORTERS), settings=None, back=None):
        made, code = self.friends_list(mods=mods)
        item = self.server.lists[made.id]
        if kind != "mods":
            item.update(kind=kind, mods=[entry.to_json() for entry in mods] if kind == "world" else [],
                        settings=settings)
            item["history"][item["revision"]] = {"description": "", "mods": item["mods"], "settings": settings}
        self.api.follow(share_code=code)
        self.view.model.load("following")
        found = next(i for i in self.view.model.lists["following"].lists if i.id == made.id)
        self.view.open_list(found, back_words=back)
        return made, item, self.view.screen

    def test_a_followed_mod_list_has_mod_settings_on_its_rows_and_download(self):
        _made, _item, screen = self.theirs()
        self.assertFalse(screen.mine)
        for entry in (S_PLUS, PRIMAL, TELEPORTERS):
            control = screen.rows[entry.id].mod_settings
            self.assertEqual(control.text(), "Mod settings")
            self.assertTrue(control.isVisibleTo(screen), entry.label)
            self.assertFalse(control.icon().isNull())
        bar = screen.get_all
        self.assertTrue(bar.start_button.isVisibleTo(self.view))
        self.assertEqual(bar.start_button.text(), "Download 2 mods")

    def test_a_list_opened_from_community_has_both_too(self):
        _made, _item, screen = self.theirs(back="Community")
        self.assertEqual(screen.back.text(), "Community")
        self.assertTrue(screen.rows[TELEPORTERS.id].mod_settings.isVisibleTo(screen))
        self.assertTrue(screen.get_all.start_button.isVisibleTo(self.view))

    def test_a_followed_world_profile_has_both(self):
        _made, _item, screen = self.theirs("world", settings={"ini": PROFILE_INI, "gameIni": ""})
        self.assertTrue(screen.rows[TELEPORTERS.id].mod_settings.isVisibleTo(screen))
        self.assertTrue(screen.get_all.start_button.isVisibleTo(self.view))
        self.assertFalse(screen.settings_link.isHidden())

    def test_his_own_world_and_settings_profiles_have_them(self):
        made = self.api.save(name="Whole world", kind="world", mods=[S_PLUS, PRIMAL],
                             settings=Settings(PROFILE_INI, "", None))
        self.view.model.load("mine")
        self.view.open_list(made)
        screen = self.view.screen
        self.assertTrue(screen.rows[PRIMAL.id].mod_settings.isVisibleTo(screen))
        self.assertTrue(screen.get_all.start_button.text().startswith("Download 1 mod"))
        rates = self.api.save(name="Rates", kind="settings", settings=Settings(PROFILE_INI, "", None))
        self.view.open_list(rates)
        screen = self.view.screen
        self.assertFalse(screen.settings_link.mods.isHidden(), "a settings profile: Mod settings beside its link")
        self.assertFalse(screen.get_all.isVisibleTo(self.view), "no mods, nothing to download")

    def test_mod_settings_on_a_followed_mod_list_lands_in_his_own_copy(self):
        made, item, screen = self.theirs()
        before = (item["revision"], list(item["mods"]), item.get("settings"))
        self.accepting(lambda dialog: dialog.controls["TeleportCooldown"].setValue(45))
        screen.rows[TELEPORTERS.id].mod_settings.click()
        self.assertEqual((item["revision"], list(item["mods"]), item.get("settings")), before, "never theirs")
        copy = self.view.screen
        self.assertIsNot(copy, screen)
        self.assertEqual(copy.name, f"{made.name} · with settings")
        self.assertEqual((copy.kind, copy.mine), ("world", True))
        self.assertEqual([entry.id for entry in copy.draft], [S_PLUS.id, PRIMAL.id, TELEPORTERS.id],
                         "the same mods in the same order")
        stored = self.server.lists[copy.full.id]
        self.assertEqual(stored["owner"], self.server.user)
        text = copy.settings_card.texts["ini"].toPlainText()
        self.assertEqual(profiles.section_values(text, "AwesomeTeleporters")["TeleportCooldown"], "45")
        self.assertIn((mods_list_settings.SAVED_OWN_COPY, copy.name), self.toasts)
        saves = [body for path, body in self.server.calls if path == "modlists/save"]
        self.assertTrue(all(body.get("id") != made.id for body in saves), "no save ever names their list")

    def test_a_followed_settings_profile_is_copied_as_a_settings_profile(self):
        made, item, screen = self.theirs("settings", settings={"ini": PROFILE_INI, "gameIni": ""})

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, profiles_view.ModFieldsDialog):
                dialog.controls["TeleportCooldown"].setValue(60)
                return Dialog.DialogCode.Accepted
            from PySide6.QtWidgets import QPushButton
            next(b for b in dialog.findChildren(QPushButton) if b.text().startswith("Awesome Teleporters")).click()
            return Dialog.DialogCode.Accepted
        self.fake_exec = run
        screen.settings_link.mods.click()
        self.assertEqual(item["settings"]["ini"], PROFILE_INI, "never theirs")
        copy = self.view.screen
        self.assertEqual((copy.name, copy.kind, copy.mine), (f"{made.name} · with settings", "settings", True))
        text = copy.settings_card.texts["ini"].toPlainText()
        self.assertEqual(profiles.section_values(text, "AwesomeTeleporters")["TeleportCooldown"], "60")
        self.assertEqual(profiles.section_values(text, "ServerSettings"), {"XPMultiplier": "3.0"})

    def test_the_copy_made_before_is_opened_again(self):
        made, _item, screen = self.theirs()
        self.accepting()
        screen.rows[TELEPORTERS.id].mod_settings.click()
        first = self.view.screen.full.id
        self.view.model.load("mine")
        self.theirs_again = next(i for i in self.view.model.lists["following"].lists if i.id == made.id)
        self.view.open_list(self.theirs_again)
        self.view.screen.rows[TELEPORTERS.id].mod_settings.click()
        self.assertEqual(self.view.screen.full.id, first, "no second copy for the same mods")


# B2 and B3: New world ----------------------------------------------------------------------------------------
class WorldCase(unittest.TestCase):
    """New world against the fake Mods server and a fake worlds site (as test_build26_mods' own harness)."""

    setUp = b26.NewWorldFromAList.setUp

    def followed(self, **save):
        made = self.api.save(**save)
        code, _ = self.api.share(made.id)
        self.server.lists[made.id]["owner"] = "friend"
        self.api.follow(share_code=code)
        return made

    def use(self, made):
        self.view.show_step(1)
        self.picker.show_all_lists()
        self.picker.choice_rows[made.id].use.click()

    def note(self):
        return self.picker.list_note.text.text()

    def creates(self):
        return [body for path, body in self.social.calls if path == "worlds/create"]


class MixSources(WorldCase):
    def test_all_three_kinds_are_in_the_one_picker_under_mine_and_following(self):
        mods = self.api.save(name="Starter", mods=[PRIMAL, S_PLUS])
        rates = self.api.save(name="Rates", kind="settings", settings=Settings(RATES_INI, "", None))
        world = self.api.save(name="Whole world", kind="world", mods=[TELEPORTERS],
                              settings=Settings(PROFILE_INI, "", "Ragnarok"))
        theirs = [self.followed(name="Bence’s pack", mods=[S_PLUS]),
                  self.followed(name="Bence’s rates", kind="settings", settings=Settings(RATES_INI, "", None)),
                  self.followed(name="Bence’s world", kind="world", mods=[PRIMAL],
                                settings=Settings(PROFILE_INI, "", None))]
        self.view.show_step(1)
        self.picker.show_all_lists()
        rows = self.picker.choice_rows
        keys = list(rows)
        self.assertEqual(set(keys[:3]), {mods.id, rates.id, world.id})
        self.assertEqual(set(keys[3:]), {item.id for item in theirs})
        self.assertEqual({rows[key].choice.kind for key in keys[:3]}, {"mods", "settings", "world"})
        self.assertEqual({rows[key].choice.kind for key in keys[3:]}, {"mods", "settings", "world"})
        heads = self.picker.group_heads
        self.assertEqual([head.text() for head in heads], ["Mine", "Following"])
        layout = self.picker.list_rows
        self.assertEqual(layout.indexOf(heads[0]), 0)
        self.assertEqual(layout.indexOf(heads[1]), 4, "after his three, before the followed ones")
        for head in heads:
            self.assertFalse(head.isHidden())

    def test_a_group_with_nothing_in_it_has_no_heading(self):
        self.api.save(name="Starter", mods=[PRIMAL])
        self.view.show_step(1)
        self.assertEqual([head.text() for head in self.picker.group_heads], ["Mine"])

    def test_a_settings_profile_after_a_mod_list_keeps_the_mods_and_names_both(self):
        mods = self.api.save(name="Starter", mods=[PRIMAL, S_PLUS])
        rates = self.api.save(name="Rates", kind="settings", settings=Settings(RATES_INI, "", None))
        self.use(mods)
        self.assertEqual(self.note(), "Mods from Starter")
        self.use(rates)
        draft = self.view.draft
        self.assertEqual([mod[0] for mod in draft.mods], [PRIMAL.id, S_PLUS.id])
        self.assertEqual(dict(draft.edits)["TamingSpeedMultiplier"], 5.0)
        self.assertEqual(self.note(), "Mods from Starter · Settings from Rates")
        self.assertEqual(self.picker.list_link(), (mods.id, mods.revision, "follow"), "still the list's mods")
        body = request_body(replace(draft, name="Mixed"))
        self.assertEqual([mod["id"] for mod in body["mods"]], [PRIMAL.id, S_PLUS.id])
        self.assertEqual(body["settings"]["TamingSpeedMultiplier"], 5.0)

    def test_a_mod_list_after_a_settings_profile_keeps_the_settings(self):
        mods = self.api.save(name="Starter", mods=[PRIMAL, S_PLUS])
        rates = self.api.save(name="Rates", kind="settings", settings=Settings(RATES_INI, "", None))
        self.use(rates)
        self.assertEqual(self.note(), "Settings from Rates")
        self.use(mods)
        draft = self.view.draft
        self.assertEqual([mod[0] for mod in draft.mods], [PRIMAL.id, S_PLUS.id])
        self.assertEqual(dict(draft.edits)["TamingSpeedMultiplier"], 5.0)
        self.assertEqual(self.note(), "Mods from Starter · Settings from Rates")

    def test_a_second_settings_profile_replaces_the_first(self):
        rates = self.api.save(name="Rates", kind="settings", settings=Settings(RATES_INI, "", None))
        other = self.api.save(name="XP only", kind="settings",
                              settings=Settings("[ServerSettings]\nXPMultiplier=2.0\n", "", None))
        self.use(rates)
        self.use(other)
        self.assertEqual(dict(self.view.draft.edits), {"XPMultiplier": 2.0}, "never one on top of the other")
        self.assertEqual(self.note(), "Settings from XP only")

    def test_a_world_profile_replaces_both(self):
        mods = self.api.save(name="Starter", mods=[PRIMAL, S_PLUS])
        rates = self.api.save(name="Rates", kind="settings", settings=Settings(RATES_INI, "", None))
        world = self.api.save(name="Whole world", kind="world", mods=[TELEPORTERS],
                              settings=Settings(PROFILE_INI, "", "Ragnarok"))
        self.use(mods)
        self.use(rates)
        self.use(world)
        draft = self.view.draft
        self.assertEqual([mod[0] for mod in draft.mods], [TELEPORTERS.id])
        self.assertEqual(dict(draft.edits), {"XPMultiplier": 3.0}, "the settings profile's taming rate is gone")
        self.assertEqual(draft.map_name, "Ragnarok")
        self.assertEqual(self.note(), "Mods from Whole world · Settings from Whole world")
        self.assertEqual(self.picker.list_link(), (world.id, world.revision, "follow"))

    def test_undo_puts_the_settings_and_their_name_back(self):
        rates = self.api.save(name="Rates", kind="settings", settings=Settings(RATES_INI, "", None))
        other = self.api.save(name="XP only", kind="settings",
                              settings=Settings("[ServerSettings]\nXPMultiplier=2.0\n", "", None))
        self.use(rates)
        self.use(other)
        title, _body, _tone, (word, undo) = self.harness.toasts[-1]
        self.assertEqual((title, word), ("Settings changed", "Undo"))
        undo()
        self.assertEqual(dict(self.view.draft.edits), {"TamingSpeedMultiplier": 5.0})
        self.assertEqual(self.note(), "Settings from Rates")

    def test_a_profile_on_this_pc_follows_the_same_rule(self):
        self.library.save(profiles.Profile(settings=(("XPMultiplier", "4.0"),)), "settings", "PC rates")
        mods = self.api.save(name="Starter", mods=[PRIMAL, S_PLUS])
        self.use(mods)
        self.view.show_step(1)
        self.picker.show_all_lists()
        row = next(row for key, row in self.picker.choice_rows.items() if key.startswith("pc:"))
        row.use.click()
        self.assertEqual([mod[0] for mod in self.view.draft.mods], [PRIMAL.id, S_PLUS.id], "the mods stay")
        self.assertEqual(dict(self.view.draft.edits)["XPMultiplier"], 4.0)
        self.assertEqual(self.note(), "Mods from Starter · Settings from PC rates")
        self.assertIsNotNone(self.picker.list_link())

    def test_a_followed_list_is_copied_in_and_the_world_keeps_it(self):
        theirs = self.followed(name="Bence’s pack", mods=[S_PLUS, PRIMAL])
        self.use(theirs)
        self.assertEqual([mod[0] for mod in self.view.draft.mods], [S_PLUS.id, PRIMAL.id])
        self.assertFalse(self.picker.follow.isChecked(), "off: the owner's changes don't reach the world")
        self.assertEqual(self.picker.follow_line.text(), mod_picker.FOLLOW_LINE_THEIRS)
        self.assertFalse(self.picker.follow_row.isHidden(), "the switch is there, with what on does in words")
        self.assertEqual(self.picker.list_link(), (theirs.id, theirs.revision, "pinned"))
        world_id = "11111111-2222-4333-8444-555555555555"
        self.assertTrue(self.view.link_list(world_id))
        self.assertEqual(self.server.worlds[world_id]["modlistSync"], "pinned")
        body = request_body(replace(self.view.draft, name="Mine now"))
        self.assertEqual([mod["id"] for mod in body["mods"]], [S_PLUS.id, PRIMAL.id], "the world's own mod set")

    def test_use_in_a_world_starts_someone_elses_list_on_keep_this_version(self):
        theirs = self.followed(name="Bence’s pack", mods=[S_PLUS])
        model = SimpleNamespace(worlds=lambda: [("w1", "Primal Sunday")])
        dialog = mods_dialogs.UseInWorld(None, model, self.api.get(theirs.id), lambda *a: None)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.sync, "pinned")
        mine = self.api.save(name="Starter", mods=[S_PLUS])
        dialog = mods_dialogs.UseInWorld(None, model, mine, lambda *a: None)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.sync, "follow")


class QuickSheet(WorldCase):
    def sheet(self, full):
        dialog = quick_world.QuickWorld(None, self.view, full)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_a_mod_list_asks_for_a_name_a_map_and_who_can_play(self):
        full = self.api.save(name="Primal  Fear Ragnarok", mods=[PRIMAL, S_PLUS])
        dialog = self.sheet(full)
        self.assertEqual(dialog.name.text(), "Primal Fear Ragnarok", "the list's name, ready to change")
        self.assertTrue(dialog.needs_map)
        self.assertIn("Ragnarok", dialog.tiles)
        self.assertTrue(dialog.tiles["The Island"].isChecked())
        self.assertEqual([key[0] for key in dialog.who_rows], ["solo", "friends"])
        self.assertTrue(dialog.who_rows[("solo", "")].isChecked(), "Only me unless he says otherwise")
        self.assertEqual(dialog.who_rows[("solo", "")].title.text(), "Only me")
        self.assertEqual(dialog.confirm_button.text(), "Create world")
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.more.text(), "More options")
        self.assertFalse(dialog.more.icon().isNull())
        self.assertEqual(dialog.detail.textFormat(), Qt.TextFormat.PlainText, "the name may be someone else's")
        for control in (dialog.more, dialog.confirm_button, dialog.cancel_button, *dialog.who_rows.values(),
                        *dialog.tiles.values()):
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_a_world_profile_with_a_map_asks_for_no_map(self):
        full = self.api.save(name="Whole world", kind="world", mods=[TELEPORTERS],
                             settings=Settings(PROFILE_INI, "", "Ragnarok"))
        dialog = self.sheet(full)
        self.assertFalse(dialog.needs_map)
        self.assertEqual(dialog.tiles, {})
        self.assertIsNone(dialog.map_name())
        without = self.api.save(name="No map", kind="world", mods=[TELEPORTERS],
                                settings=Settings(PROFILE_INI, "", None))
        self.assertTrue(self.sheet(without).needs_map)

    def test_create_sends_a_body_the_site_takes_through_new_worlds_own_path(self):
        full = self.api.save(name="Primal Fear Ragnarok", mods=[PRIMAL, ModEntry("1404697612", "")])
        dialog = self.sheet(full)
        dialog.tiles["Ragnarok"].setChecked(True)
        dialog.confirm_button.click()
        (body,) = self.creates()
        validator = social._REQUESTS["worlds/create"]
        self.assertIsNone(social.request_problem(validator, body))
        self.assertTrue(validator.is_valid(body))
        self.assertEqual(body, request_body(create_world.Draft(
            name="Primal Fear Ragnarok", map_name="Ragnarok", who="solo",
            mods=((PRIMAL.id, "Primal Fear", True), ("1404697612", body["mods"][1]["label"], True)))),
            "the same body New world makes")
        self.assertEqual((body["name"], body["mapId"], body["privacy"]), ("Primal Fear Ragnarok", "Ragnarok",
                                                                         "private"))
        self.assertTrue(all(mod.get("label") for mod in body["mods"]), "every mod with a label")
        self.assertEqual(dialog.created, NEW_ID)
        self.assertEqual(dialog.result(), Dialog.DialogCode.Accepted)
        self.assertEqual(self.server.worlds[NEW_ID]["modlistId"], full.id, "linked to the list")
        self.assertEqual(self.server.worlds[NEW_ID]["modlistSync"], "follow")
        self.assertIn("World created", [toast[0] for toast in self.harness.toasts])
        self.assertFalse(self.view.draft.touched(), "New world is fresh again")

    def test_a_world_profile_brings_its_mods_settings_and_map(self):
        full = self.api.save(name="Whole world", kind="world", mods=[PRIMAL, TELEPORTERS],
                             settings=Settings(PROFILE_INI, "", "Ragnarok"))
        dialog = self.sheet(full)
        dialog.who_rows[("friends", "")].click()
        dialog.confirm_button.click()
        (body,) = self.creates()
        self.assertTrue(social._REQUESTS["worlds/create"].is_valid(body))
        self.assertEqual((body["mapId"], body["privacy"]), ("Ragnarok", "invite"))
        self.assertEqual(body["settings"]["XPMultiplier"], 3.0)
        self.assertEqual([mod["id"] for mod in body["mods"]], [PRIMAL.id, TELEPORTERS.id])
        self.assertIn("[AwesomeTeleporters]", body["iniOverrides"])
        self.assertNotIn("Settings changed", [toast[0] for toast in self.harness.toasts], "no Undo to nowhere")

    def test_a_settings_profile_makes_a_world_without_mods(self):
        full = self.api.save(name="Rates", kind="settings", settings=Settings(RATES_INI, "", None))
        dialog = self.sheet(full)
        self.assertTrue(dialog.needs_map)
        dialog.confirm_button.click()
        (body,) = self.creates()
        self.assertTrue(social._REQUESTS["worlds/create"].is_valid(body))
        self.assertNotIn("mods", body)
        self.assertEqual(body["settings"]["TamingSpeedMultiplier"], 5.0)
        self.assertNotIn(NEW_ID, self.server.worlds, "a settings profile sets no mods: nothing to link")

    def test_someone_elses_list_is_copied_in_and_pinned(self):
        theirs = self.followed(name="Bence’s pack", mods=[S_PLUS])
        dialog = self.sheet(self.api.get(theirs.id))
        dialog.confirm_button.click()
        self.assertEqual(self.server.worlds[NEW_ID]["modlistSync"], "pinned")

    def test_a_crew_is_a_choice_when_he_has_one(self):
        crew = SimpleNamespace(crew_id="c0ffee00-0000-4000-8000-000000000001", name="Night shift")
        self.social.crews = (crew,)
        full = self.api.save(name="Starter", mods=[PRIMAL])
        dialog = self.sheet(full)
        row = dialog.who_rows[("crew", crew.crew_id)]
        self.assertEqual(row.title.text(), "Everyone in Night shift")
        self.assertEqual(row.title.textFormat(), Qt.TextFormat.PlainText)
        row.click()
        self.assertEqual([key[0] for key, shown in dialog.who_rows.items() if shown.isChecked()], ["crew"])
        dialog.confirm_button.click()
        (body,) = self.creates()
        self.assertTrue(social._REQUESTS["worlds/create"].is_valid(body))
        self.assertEqual((body["privacy"], body["crewId"]), ("crew", crew.crew_id))

    def test_a_name_he_already_has_or_none_keeps_create_off(self):
        self.harness.web.worlds = [{"worldId": "w1", "name": "Starter", "role": "owner"}]
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("already have a world called Starter", dialog.status.text.text())
        dialog.name.setText("Starter two")
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.status.text.text(), "")
        dialog.name.setText("  ")
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.accept()
        self.assertEqual(self.creates(), [], "nothing is sent")

    def test_a_refusal_is_said_in_the_sheet_and_it_stays_open(self):
        self.social.replies["worlds/create"] = (None, "That name isn’t allowed.", "invalid_request")
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        dialog.confirm_button.click()
        self.assertIsNone(dialog.created)
        self.assertNotEqual(dialog.result(), Dialog.DialogCode.Accepted)
        self.assertIn("That name isn’t allowed.", dialog.status.text.text())
        self.assertEqual(dialog.confirm_button.text(), "Create world")
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertFalse(self.view.creating)

    def test_a_profile_the_host_would_refuse_never_becomes_a_world(self):
        bad = self.api.save(name="Rates", kind="settings", settings=Settings(RATES_INI, "", None))
        full = replace(bad, settings=Settings("[AwesomeTeleporters]\nPanelURL=http://example.com/x\n", "", None))
        dialog = self.sheet(full)
        with mock.patch("sharever_connect.ini_safety.profile_problem",
                        return_value=("GameUserSettings.ini", "remote_url", "PanelURL")):
            dialog.confirm_button.click()
        self.assertEqual(self.creates(), [])
        self.assertTrue(dialog.status.text.text())
        self.assertEqual(self.dialogs, [], "said in the sheet, not in a second dialog")

    def test_more_options_opens_the_full_flow_filled_in(self):
        full = self.api.save(name="Primal Fear Ragnarok", mods=[PRIMAL, S_PLUS])
        dialog = self.sheet(full)
        dialog.name.setText("Sunday world")
        dialog.tiles["Ragnarok"].setChecked(True)
        dialog.more.click()
        self.assertEqual(self.creates(), [])
        self.assertEqual(self.harness.opened, [NEW_WORLD])
        draft = self.view.draft
        self.assertEqual((draft.name, draft.map_name, draft.who), ("Sunday world", "Ragnarok", "solo"))
        self.assertEqual([mod[0] for mod in draft.mods], [PRIMAL.id, S_PLUS.id])
        self.assertEqual(self.view.name_field.text(), "Sunday world")
        self.assertTrue(self.view.solo_card.isChecked())
        self.assertEqual(self.view.step, 0)
        self.assertEqual(self.picker.list_link(), (full.id, full.revision, "follow"))

    def test_offline_says_so_and_sends_nothing(self):
        self.social.session.appear_offline = True
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.status.text.text(), create_world.OFFLINE_TEXT)

    def test_the_mods_page_opens_the_sheet_for_new_world_with_this_list(self):
        from sharever_connect.views import mods_page
        full = self.api.save(name="Starter", mods=[PRIMAL])
        page = SimpleNamespace(create_view=lambda: self.view, window=lambda: None)
        self.assertTrue(mods_page.ModsView.new_world_with(page, full))
        self.assertIsInstance(self.dialogs[-1], quick_world.QuickWorld)
        self.assertIs(self.dialogs[-1].full, full)
        self.dialogs[-1].deleteLater()

    def test_the_sheet_fits_its_words_with_and_without_the_map(self):
        for full in (self.api.save(name="Starter", mods=[PRIMAL]),
                     self.api.save(name="Whole world", kind="world", mods=[TELEPORTERS],
                                   settings=Settings(PROFILE_INI, "", "Ragnarok"))):
            dialog = self.sheet(full)
            dialog.show()
            APP.processEvents()
            dialog.fit()
            self.assertLessEqual(dialog.more.geometry().right(), dialog.cancel_button.geometry().left())
            for row in dialog.who_rows.values():
                self.assertGreaterEqual(row.height(), row.minimumSizeHint().height())
                self.assertLessEqual(row.geometry().right(), dialog.width())
            dialog.hide()


# Part C: the Mod settings card, and the ways back to the game's defaults ----------------------------------------
class ModSettingsCard(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.harness = Harness(FakeSocial())
        self.view = self.harness.view
        self.addCleanup(self.view.deleteLater)
        self.view.library = lambda: profiles.Library(self.folder.name + "/profiles")
        self.view.say_problem = lambda text: None
        self.picker = self.view.mod_picker
        self.card = self.view.mod_settings_card

    def import_zip(self, without=()):
        self.view.show_step(1)
        self.view.import_path(sample_zip(self.folder.name))
        for row in self.view.reviewing.rows:
            row.choice.set_kept(row.group.key not in without)
        self.view.go_on()

    def toast(self, title):
        return next(toast for toast in reversed(self.harness.toasts) if toast[0] == title)

    def overrides(self):
        body = request_body(replace(self.view.draft, name="World"))
        return body.get("iniOverrides", ""), body.get("gameIniOverrides", "")

    def test_the_card_counts_what_is_set_for_mods_that_are_in_the_world(self):
        self.import_zip()
        self.assertEqual(self.card.summary.text(), "21 values in 5 mods")
        self.picker.remove(TELEPORTERS.id)
        self.assertEqual(self.card.summary.text(), "6 values in 4 mods", "15 of them were the teleporters'")
        self.assertNotIn("AwesomeTeleporters", dict(self.view.draft.sections))

    def test_removing_a_mod_takes_its_settings_along_and_says_so_with_undo(self):
        self.import_zip()
        before = self.view.draft
        self.picker.remove(TELEPORTERS.id)
        title, body, _tone, (word, undo) = self.toast("Mod settings removed")
        self.assertIn("Awesome Teleporters!", body)
        self.assertEqual(word, "Undo")
        self.assertNotIn("[AwesomeTeleporters]", self.overrides()[0], "never written without its mod")
        undo()
        self.assertEqual(self.view.draft, before)
        self.assertEqual(self.card.summary.text(), "21 values in 5 mods")
        self.assertIn(TELEPORTERS.id, [mod[0] for mod in self.picker.mods])

    def test_moving_or_turning_a_mod_off_keeps_its_settings(self):
        self.import_zip()
        self.picker.toggle(TELEPORTERS.id, False)
        self.picker.move(TELEPORTERS.id, -1)
        self.assertEqual(self.card.summary.text(), "21 values in 5 mods")
        self.assertNotIn("Mod settings removed", [toast[0] for toast in self.harness.toasts])

    def test_what_he_saw_no_mods_and_game_defaults_but_21_values_in_5_mods(self):
        """build22: an import's mod lines stayed in the draft after its mods went, were counted, and would have
        been written into the new world (iniOverrides)."""
        self.import_zip()
        for mod_id in [mod[0] for mod in self.picker.mods]:
            self.picker.remove(mod_id)
        self.assertEqual(self.view.mods_card.summary.text(), "None yet. Paste a Workshop ID or link")
        self.assertTrue(self.view.styles["defaults"].isChecked())
        self.assertTrue(self.card.isHidden(), "no mods: no mod settings")
        self.assertEqual(self.view.draft.sections, ())
        gus, _game = self.overrides()
        for section in ("AwesomeTeleporters", "AwesomeSpyGlass", "DinoStorageV2"):
            self.assertNotIn(section, gus)

    def test_mod_settings_imported_without_their_mods_wait_and_are_not_sent(self):
        self.import_zip(without={"mods"})
        self.assertEqual(self.view.draft.mods, ())
        self.assertEqual(len(self.view.draft.sections), 5, "kept, as he chose in the review")
        self.assertFalse(self.card.isHidden())
        self.assertEqual(self.card.summary.text(), "Add mods to change their settings")
        self.assertIn("aren’t in this world", self.view.parked_line.text())
        self.assertIn("Awesome Teleporters!", self.view.parked_line.text())
        gus, game = self.overrides()
        self.assertNotIn("[AwesomeTeleporters]", gus, "not one mod line goes out without its mod")
        self.assertIn("HarvestResourceItemAmountClassMultipliers", game, "the resource rows still do")
        self.picker.add_found(SimpleNamespace(id=TELEPORTERS.id, title="Awesome Teleporters!"))
        self.assertEqual(self.card.summary.text(), "15 values in 1 mod")
        self.assertIn("[AwesomeTeleporters]", self.overrides()[0])
        self.assertIn("4 mods", self.view.parked_line.text())

    def test_one_mod_back_to_game_default(self):
        self.import_zip()
        control = self.view.mod_reset_buttons[TELEPORTERS.id]
        self.assertEqual(control.text(), "Reset to game default")
        self.assertFalse(control.icon().isNull())
        self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        before = self.view.draft
        control.click()
        draft = self.view.draft
        self.assertNotIn("AwesomeTeleporters", dict(draft.sections))
        self.assertEqual(len(draft.sections), 4)
        self.assertEqual((draft.mods, draft.edits, draft.resources, draft.other),
                         (before.mods, before.edits, before.resources, before.other), "nothing else changes")
        self.assertEqual(self.card.summary.text(), "6 values in 4 mods")
        self.toast("Awesome Teleporters!: back to game default")[3][1]()
        self.assertEqual(self.view.draft, before)

    def test_all_mod_settings_back_to_game_default(self):
        self.import_zip()
        before = self.view.draft
        self.assertEqual(self.view.reset_all_button.text(), "Reset all mod settings to game default")
        self.view.reset_all_button.click()
        draft = self.view.draft
        self.assertEqual(draft.sections, ())
        self.assertTrue(self.card.isHidden())
        self.assertEqual((draft.mods, draft.edits, draft.resources, draft.other),
                         (before.mods, before.edits, before.resources, before.other),
                         "the mods, the settings, the resource rows and the extra lines stay")
        self.assertEqual(self.overrides()[0].count("[Awesome"), 0)

    def test_start_over_clears_everything_the_import_brought_but_the_mods(self):
        self.import_zip()
        self.view.pve.setChecked(False)
        before = self.view.draft
        self.assertFalse(self.view.start_over_row.isHidden())
        self.assertEqual(self.view.start_over_button.text(), "Start over")
        self.assertFalse(self.view.start_over_button.icon().isNull())
        self.assertIn("21 mod settings", self.view.brought_line.text())
        self.assertIn("10 resource rows", self.view.brought_line.text())
        self.view.start_over_button.click()
        draft = self.view.draft
        self.assertEqual((draft.edits, draft.sections, draft.resources, draft.other), ((), (), (), ()))
        self.assertEqual((draft.style, draft.pve, draft.family), ("defaults", True, True))
        self.assertEqual(draft.mods, before.mods, "the mods stay")
        self.assertEqual(len(self.picker.mods), 11)
        self.assertTrue(self.view.pve.isChecked())
        self.assertTrue(self.card.isHidden())
        self.assertTrue(self.view.start_over_row.isHidden(), "nothing left to clear")
        body = request_body(replace(draft, name="World"))
        self.assertNotIn("iniOverrides", body)
        self.assertNotIn("gameIniOverrides", body)
        self.assertEqual(body["settings"], request_body(create_world.Draft(name="World"))["settings"])
        self.toast("Started over")[3][1]()
        self.assertEqual(self.view.draft, before)
        self.assertFalse(self.view.pve.isChecked())
        self.assertEqual(self.card.summary.text(), "21 values in 5 mods")

    def test_start_over_is_not_there_on_a_fresh_step(self):
        self.view.show_step(1)
        self.assertTrue(self.view.start_over_row.isHidden())
        self.assertFalse(self.view.start_over())
        self.view.pve.setChecked(False)
        self.assertFalse(self.view.start_over_row.isHidden(), "his own change counts too")

    def test_pressing_game_defaults_clears_the_import_and_says_so_with_undo(self):
        self.import_zip()
        before = self.view.draft
        self.assertTrue(self.view.styles["defaults"].isChecked(), "an import leaves Game defaults chosen")
        self.view.styles["defaults"].click()
        draft = self.view.draft
        self.assertEqual((draft.edits, draft.sections, draft.resources, draft.other), ((), (), (), ()))
        self.assertEqual(draft.mods, before.mods)
        self.assertTrue(self.card.isHidden())
        title, body, _tone, (word, undo) = self.toast("Back to game defaults")
        self.assertIn("mod settings", body)
        self.assertEqual(word, "Undo")
        undo()
        self.assertEqual(self.view.draft, before)
        self.assertEqual(self.card.summary.text(), "21 values in 5 mods")

    def test_coming_back_to_game_defaults_from_another_style_clears_it_too(self):
        self.import_zip()
        self.view.styles["pvp1000"].setChecked(True)
        self.assertEqual(len(self.view.draft.sections), 5, "another play style keeps the mod settings")
        self.view.styles["defaults"].setChecked(True)
        self.assertEqual(self.view.draft.sections, ())
        self.assertEqual(self.view.draft.resources, ())
        self.assertIn("Back to game defaults", [toast[0] for toast in self.harness.toasts])

    def test_a_press_on_the_chosen_style_with_nothing_changed_does_nothing(self):
        self.view.show_step(1)
        self.view.styles["defaults"].click()
        self.assertEqual(self.harness.toasts, [])
        self.assertFalse(self.view.draft.touched())

    def test_sections_connect_has_no_form_for_are_extra_lines_and_still_sent(self):
        draft = create_world.Draft(name="World", sections=(("SomeOtherMod", (("Speed", "2"),)),))
        self.assertEqual(create_world.world_sections(draft), draft.sections)
        self.assertEqual(create_world.brought(draft), {"extra lines": 1})
        self.assertIn("[SomeOtherMod]", request_body(draft)["iniOverrides"])
        self.assertEqual(create_world.started_over(draft).sections, ())


# Part D: Mod settings from every mod row -----------------------------------------------------------------------
class Reports:
    """Connect's reports as the request needs them: what was sent, and an entry that says it went."""

    def __init__(self):
        self.sent = []

    def send(self, draft):
        self.sent.append(draft)
        return SimpleNamespace(status="sent"), None


def at_once(owner, key, work, done):
    done(work())


class NewWorldRows(WorldCase):
    def setUp(self):
        WorldCase.setUp(self)
        patcher = mock.patch("sharever_connect.background.read_later", at_once)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.reports = self.harness.ctx.reports = Reports()

    def test_every_row_has_mod_settings_and_one_without_a_form_asks_for_it(self):
        made = self.api.save(name="Starter", mods=[S_PLUS, TELEPORTERS])
        self.use(made)
        for entry in (S_PLUS, TELEPORTERS):
            control = self.picker.row_of[entry.id].mod_settings
            self.assertEqual(control.text(), "Mod settings")
            self.assertFalse(control.icon().isNull())
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.run_dialog = lambda dialog: self.dialogs.append(dialog) or Dialog.DialogCode.Accepted
        self.picker.row_of[S_PLUS.id].mod_settings.click()
        sheet = self.dialogs[-1]
        self.assertEqual(sheet.heading.text(), mods_list_settings.NOT_READY)
        self.assertEqual(sheet.confirm_button.text(), "Request easy settings")
        (draft,) = self.reports.sent
        self.assertIn(mods_list_settings.REQUEST_MARK, draft.text)
        self.assertIn(f"Workshop ID: {S_PLUS.id}", draft.text)
        self.assertIn("Wanted: easy settings", draft.text)
        self.assertEqual(self.view.draft.sections, (), "asking changes nothing in the world")
        self.assertIn("Request sent", [toast[0] for toast in self.harness.toasts])

    def test_without_reports_the_sheet_says_so_and_sends_nothing(self):
        del self.harness.ctx.reports
        self.picker.set_mods(((S_PLUS.id, "S+", True),))
        self.run_dialog = lambda dialog: self.dialogs.append(dialog) or Dialog.DialogCode.Accepted
        self.picker.row_of[S_PLUS.id].mod_settings.click()
        self.assertFalse(self.dialogs[-1].confirm_button.isEnabled())
        self.assertEqual(self.reports.sent, [])

    def test_a_supported_mods_form_has_request_more_settings(self):
        self.picker.set_mods(((TELEPORTERS.id, "Awesome Teleporters!", True),))

        def run(dialog):
            self.dialogs.append(dialog)
            self.assertEqual(dialog.request_more.text(), "Request more settings")
            dialog.request_more.click()
            self.assertEqual(dialog.request_more.text(), "Requested")
            return 0
        self.run_dialog = run
        self.picker.row_of[TELEPORTERS.id].mod_settings.click()
        self.assertIsInstance(self.dialogs[-1], profiles_view.ModFieldsDialog)
        self.assertIn("Wanted: more settings", self.reports.sent[0].text)


class WorldTabRows(unittest.TestCase):
    WORLD_INI = "[ServerSettings]\nXPMultiplier=2.0\n\n[AwesomeTeleporters]\nTeleportCooldown=30\n"

    def tab(self, overrides=True, update=({"revision": 6}, None, None), **reply):
        from sharever_connect.views.world_mods import WorldModsTab
        from tests.test_world_settings_tab import WORLD, FakeSocial as SiteSocial
        world = {"worldId": WORLD, "revision": 5, "role": "owner", "canEdit": True, "iniOverrides": self.WORLD_INI,
                 "mods": [{"id": S_PLUS.id, "label": "Structures Plus", "enabled": True},
                          {"id": TELEPORTERS.id, "label": "Awesome Teleporters!", "enabled": True}]}
        world.update(reply)
        self.site = SiteSocial({"worlds/get": (world, None, None), "worlds/update": update})
        self.reports = Reports()
        ctx = SimpleNamespace(social=SimpleNamespace(features=SimpleNamespace(overrides=overrides)),
                              reports=self.reports, client_mods=None, host_updates=None)

        class Menu:
            def call(inner, *args):
                return self.site.call(*args)

        menu = Menu()
        menu.ctx = ctx
        self.toasts, self.dialogs = [], []
        tab = WorldModsTab(("web", {"worldId": WORLD}), menu.call, lambda *a: self.toasts.append(a),
                           lookup=lambda ids: {})
        self.addCleanup(tab.close)
        self.answer = lambda dialog: Dialog.DialogCode.Accepted
        for target in ("sharever_connect.views.world_mods.WorldModsTab.ask",):
            patcher = mock.patch(target, staticmethod(lambda dialog: self.dialogs.append(dialog) or
                                                      self.answer(dialog)))
            patcher.start()
            self.addCleanup(patcher.stop)
        for patcher in (mock.patch.object(Dialog, "exec", lambda dialog: self.dialogs.append(dialog) or
                                          self.answer(dialog)),
                        mock.patch("sharever_connect.background.read_later", at_once)):
            patcher.start()
            self.addCleanup(patcher.stop)
        return tab

    def updates(self):
        return [body for path, body in self.site.calls if path == "worlds/update"]

    def test_every_row_of_a_worlds_mods_has_mod_settings(self):
        tab = self.tab()
        for entry in (S_PLUS, TELEPORTERS):
            control = tab.picker.row_of[entry.id].mod_settings
            self.assertEqual(control.text(), "Mod settings")
            self.assertFalse(control.icon().isNull())
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_a_supported_mod_saves_into_the_worlds_own_lines(self):
        tab = self.tab()

        def change(dialog):
            self.assertEqual(dialog.values, {"TeleportCooldown": "30"}, "read from the world's lines")
            self.assertEqual(dialog.request_more.text(), "Request more settings")
            dialog.controls["TeleportCooldown"].setValue(90)
            return Dialog.DialogCode.Accepted
        self.answer = change
        tab.picker.row_of[TELEPORTERS.id].mod_settings.click()
        (body,) = self.updates()
        self.assertEqual(set(body), {"worldId", "expectedRevision", "iniOverrides"}, "the mods aren't part of it")
        self.assertEqual(body["expectedRevision"], 5)
        self.assertEqual(profiles.section_values(body["iniOverrides"], "AwesomeTeleporters"),
                         {"TeleportCooldown": "90"})
        self.assertEqual(profiles.section_values(body["iniOverrides"], "ServerSettings"), {"XPMultiplier": "2.0"})
        from sharever_connect import parity
        self.assertEqual((tab.revision, tab.ini), (6, body["iniOverrides"]))
        self.assertEqual(self.toasts[-1][0], "Mod settings saved")
        self.assertLessEqual(len(body["iniOverrides"]), parity.INI_OVERRIDE_MAX)

    def test_nothing_changed_in_the_form_sends_nothing(self):
        tab = self.tab()
        tab.picker.row_of[TELEPORTERS.id].mod_settings.click()
        self.assertEqual(self.updates(), [])

    def test_a_mod_without_a_form_opens_the_request_sheet(self):
        tab = self.tab()
        tab.picker.row_of[S_PLUS.id].mod_settings.click()
        self.assertEqual(self.dialogs[-1].heading.text(), mods_list_settings.NOT_READY)
        self.assertIn(f"Workshop ID: {S_PLUS.id}", self.reports.sent[0].text)
        self.assertIn("Asked from: World profile", self.reports.sent[0].text)
        self.assertEqual(self.updates(), [])

    def test_a_server_that_cant_keep_the_lines_says_so_and_takes_the_request(self):
        tab = self.tab(overrides=False)
        tab.picker.row_of[TELEPORTERS.id].mod_settings.click()
        sheet = self.dialogs[-1]
        self.assertEqual(sheet.detail.text(), mods_list_settings.WORLD_CANT_STORE)
        self.assertEqual(self.updates(), [], "never a save the server would drop")
        self.assertEqual(len(self.reports.sent), 1)

    def test_a_stale_world_says_so_and_reads_the_lines_again(self):
        tab = self.tab(update=(None, "stale", "stale_revision"))
        self.answer = lambda dialog: dialog.controls["TeleportCooldown"].setValue(90) or Dialog.DialogCode.Accepted
        self.site.replies["worlds/get"] = (dict(self.site.replies["worlds/get"][0], revision=9), None, None)
        tab.picker.row_of[TELEPORTERS.id].mod_settings.click()
        self.assertEqual(self.toasts[-1][:2], ("Mod settings weren’t saved",
                                               "Someone else changed this world meanwhile. Open Mod settings again."))
        self.assertEqual(tab.revision, 9)
        self.assertEqual(tab.ini, self.WORLD_INI)

    def test_someone_who_isnt_the_owner_cant_press_it(self):
        tab = self.tab(role="member", canEdit=False)
        self.assertFalse(tab.picker.isEnabled())
        self.assertFalse(tab.mod_settings(TELEPORTERS.id))
        self.assertEqual(self.updates(), [])


class SettingsProfileSection(b26.Base):
    def open(self, ini=PROFILE_INI, mine=True):
        made = self.api.save(name="Rates", kind="settings", settings=Settings(ini, "", None))
        if not mine:
            code, _ = self.api.share(made.id)
            self.server.lists[made.id]["owner"] = "friend"
            self.api.follow(share_code=code)
            self.view.model.load("following")
            made = next(i for i in self.view.model.lists["following"].lists if i.id == made.id)
        else:
            self.view.model.load("mine")
        self.view.open_list(made)
        return self.view.screen, self.view.screen.mod_settings_section

    def test_it_lists_the_mods_with_saved_values_each_with_edit(self):
        screen, section = self.open()
        self.assertTrue(section.isVisibleTo(screen))
        self.assertEqual(list(section.edit_buttons), [TELEPORTERS.id])
        control = section.edit_buttons[TELEPORTERS.id]
        self.assertEqual(control.text(), "Edit")
        self.assertFalse(control.icon().isNull())
        self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertIn("2 set", self.texts(section))
        self.assertIn("Awesome Teleporters!", self.texts(section))
        self.assertEqual(section.add.text(), "Add a mod’s settings")
        self.assertTrue(section.empty.isHidden())

    def test_edit_opens_the_form_and_the_count_follows(self):
        screen, section = self.open()

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, profiles_view.ModFieldsDialog):
                dialog.controls["AllowCorpseFinder"].setChecked(not dialog.controls["AllowCorpseFinder"].isChecked())
                return Dialog.DialogCode.Accepted
            return 0
        self.fake_exec = run
        section.edit_buttons[TELEPORTERS.id].click()
        text = screen.settings_card.texts["ini"].toPlainText()
        self.assertIn("AllowCorpseFinder", profiles.section_values(text, "AwesomeTeleporters"))
        self.assertIn("3 set", self.texts(section))
        self.assertTrue(screen.dirty(), "Save changes shows")

    def test_add_a_mods_settings_picks_from_the_mods_with_a_form(self):
        screen, section = self.open()

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, profiles_view.ModFieldsDialog):
                self.assertEqual(dialog.info.workshop_id, SPYGLASS.id)
                dialog.controls["AllowOutline"].setChecked(not dialog.controls["AllowOutline"].isChecked())
                return Dialog.DialogCode.Accepted
            from PySide6.QtWidgets import QPushButton
            names = [b.text() for b in dialog.findChildren(QPushButton) if b.text().startswith(("Awesome", "Dino"))]
            self.assertNotIn("Awesome Teleporters!", names, "it has values already: Edit is its way in")
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Awesome SpyGlass!").click()
            return Dialog.DialogCode.Accepted
        self.fake_exec = run
        section.add.click()
        self.assertEqual(set(section.edit_buttons), {TELEPORTERS.id, SPYGLASS.id})
        self.assertIn("[AwesomeSpyGlass]", screen.settings_card.texts["ini"].toPlainText())

    def test_a_profile_without_mod_settings_says_so_and_offers_add(self):
        _screen, section = self.open(ini=RATES_INI)
        self.assertFalse(section.empty.isHidden())
        self.assertEqual(section.empty.text(), mods_list_settings.NONE_SET)
        self.assertFalse(section.add.isHidden())
        self.assertEqual(section.edit_buttons, {})

    def test_a_mod_list_and_a_world_profile_have_no_such_card(self):
        for save in (dict(name="Starter", mods=[S_PLUS]),
                     dict(name="Whole", kind="world", mods=[S_PLUS], settings=Settings(PROFILE_INI, "", None))):
            made = self.api.save(**save)
            self.view.model.load("mine")
            self.view.open_list(made)
            self.assertTrue(self.view.screen.mod_settings_section.isHidden(), save["name"])

    def test_edit_on_someone_elses_settings_profile_lands_in_his_own_copy(self):
        screen, section = self.open(mine=False)
        self.fake_exec = lambda dialog: self.dialogs.append(dialog) or Dialog.DialogCode.Accepted
        section.edit_buttons[TELEPORTERS.id].click()
        copy = self.view.screen
        self.assertIsNot(copy, screen)
        self.assertEqual((copy.name, copy.kind, copy.mine), ("Rates · with settings", "settings", True))


# Part E: a click anywhere on a mod's row opens its Details ---------------------------------------------------
def click(widget, at=None):
    from PySide6.QtTest import QTest
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     at if at is not None else widget.rect().center())


def drag(widget, by):
    """Press on ``widget``, move ``by`` (x, y) pixels with the button down, and let go there."""
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    start = QPoint(6, widget.height() // 2)
    end = start + QPoint(*by)
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(widget, end)
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)


def hover(row, inside):
    from PySide6.QtCore import QEvent
    APP.sendEvent(row, QEvent(QEvent.Type.Enter if inside else QEvent.Type.Leave))


class ListRowClicks(b26.Base):
    def open(self, mine=True):
        if mine:
            made = self.api.save(name="Starter", mods=[S_PLUS, TELEPORTERS])
            self.view.model.load("mine")
        else:
            made, code = self.friends_list(mods=(S_PLUS, TELEPORTERS))
            self.api.follow(share_code=code)
            self.view.model.load("following")
            made = next(i for i in self.view.model.lists["following"].lists if i.id == made.id)
        self.opened = []
        self.view.open_mod = self.opened.append
        self.view.open_list(made)
        self.view.show()
        APP.processEvents()
        self.addCleanup(self.view.hide)
        return self.view.screen

    def test_a_click_on_the_row_opens_that_mods_details(self):
        screen = self.open()
        row = screen.rows[TELEPORTERS.id]
        click(row.name)
        self.assertEqual([item.id for item in self.opened], [TELEPORTERS.id])
        click(row, row.rect().center())
        click(row.tile)
        self.assertEqual([item.id for item in self.opened], [TELEPORTERS.id] * 3)
        self.assertEqual(row.cursor().shape(), Qt.CursorShape.PointingHandCursor)

    def test_the_rows_own_controls_only_do_their_own_job(self):
        screen = self.open()
        row = screen.rows[TELEPORTERS.id]
        for control in (row.switch, row.up, row.mod_settings, row.handle, row.remove):
            click(control)
            self.assertEqual(self.opened, [], control.accessibleName())
        self.assertNotIn(TELEPORTERS.id, screen.rows, "Remove removed it, and nothing else happened")
        row = screen.rows[S_PLUS.id]
        click(row.details)
        self.assertEqual([item.id for item in self.opened], [S_PLUS.id], "Details once, its own press")

    def test_a_drag_never_opens_details(self):
        screen = self.open()
        row = screen.rows[TELEPORTERS.id]
        far = APP.startDragDistance() + 12
        drag(row, (far, 0))
        self.assertEqual(self.opened, [])
        drag(row.handle, (0, far))
        self.assertEqual(self.opened, [])
        drag(row, (1, 1))
        self.assertEqual(len(self.opened), 1, "a hand that moved a pixel still clicked")
        drag(row, (0, row.height() + 40))
        self.assertEqual(len(self.opened), 1, "let go off the row: nothing")

    def test_the_whole_row_lights_under_the_pointer(self):
        screen = self.open()
        row = screen.rows[S_PLUS.id]
        self.assertFalse(row.row_click.hovered)
        hover(row, True)
        self.assertTrue(row.row_click.hovered)
        self.assertEqual(row.row_click.wash.geometry(), row.rect())
        self.assertTrue(row.row_click.wash.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        click(row.name)
        self.assertEqual(len(self.opened), 1, "the light never takes the click")
        hover(row, False)
        self.assertFalse(row.row_click.hovered)

    def test_a_followed_lists_rows_open_details_too(self):
        screen = self.open(mine=False)
        click(screen.rows[S_PLUS.id].name)
        self.assertEqual([item.id for item in self.opened], [S_PLUS.id])


class OtherRowClicks(unittest.TestCase):
    WORLD_INI = ""

    def picker(self):
        self.opened = []
        picker = mod_picker.ModPicker(lookup=lambda ids: {}, search=False, mod_settings=True,
                                      details=lambda mod_id, title="": self.opened.append(mod_id))
        asked = []
        picker.settings_asked.connect(asked.append)
        picker.set_mods(((S_PLUS.id, "S+", True), (TELEPORTERS.id, "Teleporters", True)))
        picker.resize(900, 300)
        picker.show()
        APP.processEvents()
        self.addCleanup(picker.deleteLater)
        return picker, asked

    def test_new_worlds_and_a_worlds_mod_rows_open_details_on_a_click(self):
        picker, asked = self.picker()
        row = picker.row_of[TELEPORTERS.id]
        click(row.title)
        self.assertEqual(self.opened, [TELEPORTERS.id])
        click(row.mod_settings)
        self.assertEqual((self.opened, asked), ([TELEPORTERS.id], [TELEPORTERS.id]), "Mod settings: its own job")
        for control in (row.switch, row.up, row.down):
            click(control)
        self.assertEqual(self.opened, [TELEPORTERS.id])
        drag(row, (APP.startDragDistance() + 12, 0))
        self.assertEqual(self.opened, [TELEPORTERS.id], "a drag opens nothing")
        click(row.details)
        self.assertEqual(self.opened, [TELEPORTERS.id] * 2)
        click(row.remove)
        self.assertEqual(self.opened, [TELEPORTERS.id] * 2)
        self.assertNotIn(TELEPORTERS.id, picker.row_of)

    def test_new_world_gives_its_rows_details(self):
        harness = Harness(FakeSocial())
        self.addCleanup(harness.view.deleteLater)
        picker = harness.view.mod_picker
        picker.set_mods(((S_PLUS.id, "S+", True),))
        row = picker.row_of[S_PLUS.id]
        self.assertEqual(row.details.text(), "Details")
        with mock.patch("sharever_connect.views.mod_sheet.open_for") as opened:
            row.row_click.action()
        (anchor, item, ctx), _ = opened.call_args
        self.assertEqual((anchor, item.id, ctx), (harness.view, S_PLUS.id, harness.ctx))

    def test_a_worlds_mods_tab_uses_the_same_rows(self):
        tab = WorldTabRows.tab(self)
        self.assertIsNotNone(tab.picker.row_of[S_PLUS.id].row_click)

    def test_the_builders_load_order_rows_open_details_and_still_drag(self):
        from sharever_connect.views import mods_builder
        opened, moved = [], []
        box = mods_builder.OrderBox(lambda mod_id, place: moved.append((mod_id, place)), opened.append)
        self.addCleanup(box.deleteLater)
        box.set([S_PLUS, TELEPORTERS, PRIMAL])
        box.resize(420, 200)
        box.show()
        APP.processEvents()
        row = box.rows[TELEPORTERS.id]
        click(row.name)
        self.assertEqual(opened, [TELEPORTERS.id])
        drag(row.handle, (0, row.height() * 2))
        self.assertEqual(opened, [TELEPORTERS.id], "the six dots only drag")
        self.assertTrue(moved, "and the drag still moves the row")
        drag(row, (APP.startDragDistance() + 12, 0))
        self.assertEqual(opened, [TELEPORTERS.id])
        plain = mods_builder.OrderBox(lambda *a: None)
        self.addCleanup(plain.deleteLater)
        plain.set([S_PLUS])
        self.assertFalse(hasattr(plain.rows[S_PLUS.id], "row_click"), "no details sheet to open: no click")


if __name__ == "__main__":
    unittest.main()
