"""review26b: what the review of build26 found. A Mod settings save writes only what the form changed and always
builds on the lines of the revision it sends; the viewer's large pictures are held apart from the logos; the short
New world sheet never stays on "Creating…", keeps a New world left half done and shows its Follow updates switch;
Mod Doctor's "Saved result" and AI time belong to the answer on screen; Browse has no Next after its last page;
a touchpad swipe steps the viewer one picture per notch; and a refused PC profile leaves the list link alone.
Against the local fakes only: nothing reaches the network and no dialog blocks."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QLabel

from sharever_connect import ark_profiles as profiles
from sharever_connect import mod_pictures, mods_ai
from sharever_connect import workshop_search as ws
from sharever_connect.components import Dialog, Hint
from sharever_connect.mods_api import ModEntry, Settings
from sharever_connect.views import create_world, mod_picker, profiles_view
from tests import test_build26_mods as b26
from tests import test_mod_gallery as gallery_tests
from tests import test_mods_doctor as doctor_tests
from tests import test_mods_pager as pager_tests
from tests import test_quick26 as q26
from tests.fake_mods_server import search_catalog
from tests.test_create_world import NEW_ID
from tests.test_mod_pictures import png
from tests.test_mods_doctor import PRIMAL, S_PLUS

APP = QApplication.instance() or QApplication([])
TELEPORTERS = ModEntry("889745138", "Awesome Teleporters!")
HOST = "https://images.steamusercontent.com/ugc/"
# A section with a key that repeats and a key no form knows, as an imported world's lines have them
LIST_INI = ("[ServerSettings]\nXPMultiplier=2.0\n\n[AwesomeTeleporters]\nTeleportCooldown=30\n"
            "AllowedDino=Rex\nAllowedDino=Raptor\nNobodyKnowsThis=7\n")


# 1: only what the form changed is written -------------------------------------------------------------------
class OnlyWhatChanged(unittest.TestCase):
    def test_changed_values_are_the_new_and_the_different_ones(self):
        before = {"A": "1", "B": "2", "C": "3"}
        self.assertEqual(profiles.changed_values(before, {"A": "1", "B": "5", "C": "3", "D": "9"}),
                         {"B": "5", "D": "9"})
        self.assertEqual(profiles.changed_values(before, dict(before)), {})

    def test_a_repeated_key_the_form_didnt_touch_keeps_every_line(self):
        values = profiles.section_values(LIST_INI, "AwesomeTeleporters")
        self.assertEqual(values["AllowedDino"], "Raptor", "the form sees the last one only")
        new = dict(values, TeleportCooldown="90")
        text = profiles.with_section(LIST_INI, "AwesomeTeleporters", profiles.changed_values(values, new))
        self.assertEqual(text, LIST_INI.replace("TeleportCooldown=30", "TeleportCooldown=90"))
        # what the save did before: every key of the section written, the list collapsed into its last line
        self.assertNotIn("AllowedDino=Rex", profiles.with_section(LIST_INI, "AwesomeTeleporters", new))


class WorldSaveKeepsOtherLines(unittest.TestCase):
    WORLD_INI = LIST_INI
    tab = q26.WorldTabRows.tab
    updates = q26.WorldTabRows.updates

    def test_a_worlds_mod_settings_save_changes_one_line_only(self):
        tab = self.tab()
        self.answer = lambda dialog: dialog.controls["TeleportCooldown"].setValue(90) or Dialog.DialogCode.Accepted
        tab.picker.row_of[TELEPORTERS.id].mod_settings.click()
        (body,) = self.updates()
        self.assertEqual(body["iniOverrides"], LIST_INI.replace("TeleportCooldown=30", "TeleportCooldown=90"))
        self.assertIn("AllowedDino=Rex\nAllowedDino=Raptor\n", body["iniOverrides"], "the list is still a list")
        self.assertIn("NobodyKnowsThis=7", body["iniOverrides"], "a key the form doesn't know is untouched")

    def test_a_new_field_goes_in_and_the_rest_stays(self):
        tab = self.tab()

        def change(dialog):
            control = dialog.controls["AllowCorpseFinder"]
            control.setChecked(not control.isChecked())
            return Dialog.DialogCode.Accepted
        self.answer = change
        tab.picker.row_of[TELEPORTERS.id].mod_settings.click()
        (body,) = self.updates()
        lines = body["iniOverrides"].splitlines()
        self.assertEqual([line for line in lines if not line.startswith("AllowCorpseFinder=")],
                         LIST_INI.splitlines(), "every line that was there is there, in its place")
        self.assertEqual(len(lines), len(LIST_INI.splitlines()) + 1)


class ProfileSaveKeepsOtherLines(b26.Base):
    open = q26.SettingsProfileSection.open

    def test_a_profiles_mod_settings_edit_changes_one_line_only(self):
        screen, section = self.open(ini=LIST_INI)

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, profiles_view.ModFieldsDialog):
                dialog.controls["TeleportCooldown"].setValue(90)
                return Dialog.DialogCode.Accepted
            return 0
        self.fake_exec = run
        section.edit_buttons[TELEPORTERS.id].click()
        text = screen.settings_card.texts["ini"].toPlainText()
        self.assertEqual(text, LIST_INI.replace("TeleportCooldown=30", "TeleportCooldown=90"))


# 2: the lines of the revision that is sent ------------------------------------------------------------------
class LinesOfTheRevision(unittest.TestCase):
    WORLD_INI = q26.WorldTabRows.WORLD_INI
    tab = q26.WorldTabRows.tab
    updates = q26.WorldTabRows.updates
    ELSEWHERE = ("[ServerSettings]\nXPMultiplier=9.0\nDayCycleSpeedScale=2.0\n\n[AwesomeTeleporters]\n"
                 "TeleportCooldown=45\n")

    def test_after_a_stale_mods_save_mod_settings_builds_on_the_new_lines(self):
        tab = self.tab()
        world = dict(self.site.replies["worlds/get"][0], revision=9, iniOverrides=self.ELSEWHERE)
        self.site.replies["worlds/get"] = (world, None, None)
        self.site.replies["worlds/update"] = [(None, "stale", "stale_revision"), ({"revision": 10}, None, None)]
        tab.picker.remove(S_PLUS.id)
        tab.save.click()   # stale: the world is read again
        self.assertEqual(tab.revision, 9)
        self.assertEqual(tab.ini, self.ELSEWHERE, "the lines that belong to revision 9, not the ones read before")

        def change(dialog):
            self.assertEqual(dialog.values, {"TeleportCooldown": "45"}, "the form shows the world as it is now")
            dialog.controls["TeleportCooldown"].setValue(90)
            return Dialog.DialogCode.Accepted
        self.answer = change
        tab.picker.row_of[TELEPORTERS.id].mod_settings.click()
        body = self.updates()[-1]
        self.assertEqual(body["expectedRevision"], 9)
        self.assertEqual(body["iniOverrides"], self.ELSEWHERE.replace("TeleportCooldown=45", "TeleportCooldown=90"),
                         "what was changed elsewhere is not put back")
        self.assertEqual(tab.revision, 10)

    def test_a_world_whose_lines_were_cleared_elsewhere_has_none(self):
        tab = self.tab()
        world = {key: value for key, value in self.site.replies["worlds/get"][0].items() if key != "iniOverrides"}
        self.site.replies["worlds/get"] = (dict(world, revision=9), None, None)
        tab.refresh_revision()
        self.assertEqual((tab.revision, tab.ini), (9, ""))

    def test_lines_never_come_without_their_revision(self):
        tab = self.tab()
        self.site.replies["worlds/get"] = ({"iniOverrides": self.ELSEWHERE}, None, None)
        tab.read_lines()
        self.assertEqual((tab.revision, tab.ini), (5, self.WORLD_INI), "a reply without a revision changes nothing")
        tab.refresh_revision()
        self.assertEqual((tab.revision, tab.ini), (5, self.WORLD_INI))


# 3: the viewer's large pictures -----------------------------------------------------------------------------
class ViewerPictures(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.asked = []
        self.pictures = mod_pictures.Pictures(self.folder, fetch=self.fetch,
                                              read_later=lambda owner, key, work, done: done(work()))
        self.mod = gallery_tests.EXTINCTION
        self.got = []

    def fetch(self, url):
        self.asked.append(url)
        return png(1920, 1080)

    def want(self, number, width=1600, height=900, fit=True):
        return self.pictures.want_preview(self, self.mod, f"{HOST}{number}/shot/", width, height, 1.0,
                                          self.got.append, fit=fit)

    @staticmethod
    def fit_keys(held):
        return [key for key in held if isinstance(key[1], tuple) and key[1][0] == "preview" and key[1][4]]

    def test_large_pictures_never_go_among_the_logos_and_only_the_last_three_stay(self):
        for number in range(6):
            self.want(number)
        self.assertEqual(len(self.got), 6)
        self.assertTrue(all(pixmap is not None and pixmap.width() == 1600 for pixmap in self.got))
        self.assertEqual(self.fit_keys(self.pictures.pixmaps), [], "none in the logos' count-capped store")
        self.assertEqual(len(self.pictures.viewer), mod_pictures.VIEWER_KEPT)
        self.assertEqual(mod_pictures.VIEWER_KEPT, 3)
        self.assertEqual([key[1][1] for key in self.pictures.viewer], [f"{HOST}{n}/shot/" for n in (3, 4, 5)])
        self.assertLessEqual(self.pictures.viewer_bytes(), mod_pictures.VIEWER_BYTES)
        self.assertLessEqual(mod_pictures.VIEWER_BYTES, 40 * 1024 ** 2)

    def test_a_resize_adds_no_copy_that_stays(self):
        for width, height in ((1600, 900), (1500, 844), (1400, 788), (1300, 731), (1200, 675)):
            self.want(1, width, height)
        self.assertEqual(self.fit_keys(self.pictures.pixmaps), [])
        self.assertEqual(len(self.pictures.viewer), 3)
        self.assertEqual(len(self.asked), 1, "the bytes are the disk cache's: Steam was asked once")

    def test_the_one_on_show_is_still_handed_back_at_once(self):
        self.want(1)
        held = self.pictures.preview_cached(self.mod, f"{HOST}1/shot/", 1600, 900, 1.0, fit=True)
        self.assertIs(held, self.got[-1])
        self.assertFalse(self.want(1), "in memory: nothing is asked")
        self.assertIs(self.got[-1], held)
        self.assertIsNone(self.pictures.preview_cached(self.mod, f"{HOST}1/shot/", 1600, 900, 1.0, fit=False))

    def test_together_they_stay_under_the_byte_cap(self):
        with mock.patch.object(mod_pictures, "VIEWER_BYTES", 1600 * 900 * 4 + 1):
            self.want(1)
            self.want(2)
            self.assertEqual(len(self.pictures.viewer), 1, "two would be over the cap: the older one went")
            self.assertEqual(next(iter(self.pictures.viewer))[1][1], f"{HOST}2/shot/")
        with mock.patch.object(mod_pictures, "VIEWER_BYTES", 1):
            self.want(3)
            self.assertEqual(len(self.pictures.viewer), 1, "the one on show always stays")

    def test_thumbnails_stay_with_the_logos(self):
        self.want(1, 256, 144, fit=False)
        self.assertEqual(len(self.pictures.pixmaps), 1)
        self.assertEqual(len(self.pictures.viewer), 0)
        self.assertIsNotNone(self.pictures.preview_cached(self.mod, f"{HOST}1/shot/", 256, 144, 1.0))


# 4, 5, 6: the short New world sheet -------------------------------------------------------------------------
class QuickSheetEnds(q26.WorldCase):
    sheet = q26.QuickSheet.sheet

    @staticmethod
    def closes(dialog):
        """Cancel, Esc or the X: True when the sheet really closed (``rejected`` went out)."""
        closed = []
        dialog.rejected.connect(lambda: closed.append(True))
        dialog.reject()
        return bool(closed)

    def idle(self, dialog):
        self.assertFalse(dialog.busy)
        self.assertEqual(dialog.confirm_button.text(), "Create world")
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertTrue(dialog.more.isEnabled())

    def test_a_create_already_on_its_way_is_said_and_the_sheet_can_be_closed(self):
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        self.view.creating = True   # New world's own create hasn't been answered yet
        dialog.confirm_button.click()
        self.assertEqual(dialog.status.text.text(), "A world is already being created. Wait for it to finish.")
        self.idle(dialog)
        self.assertEqual(self.creates(), [], "nothing was sent")
        self.assertIsNone(self.view.quick, "the create on its way keeps its own answers")
        self.assertTrue(self.closes(dialog))

    def test_a_view_that_says_no_without_a_reason_still_ends_the_wait(self):
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        with mock.patch.object(self.view, "quick_create", lambda *args, **kwargs: False):
            dialog.confirm_button.click()
        self.assertEqual(dialog.status.text.text(), create_world.ALREADY_CREATING)
        self.idle(dialog)
        self.assertTrue(self.closes(dialog))

    def test_a_crash_on_the_way_ends_the_wait_with_plain_words(self):
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        with mock.patch.object(self.picker, "use_list", side_effect=RuntimeError("boom")), \
                self.assertLogs("sharever_connect.views.quick_world", "ERROR"):
            dialog.confirm_button.click()
        self.assertEqual(dialog.status.text.text(), "The world wasn’t created. Try again.")
        self.idle(dialog)
        self.assertIsNone(self.view.quick)
        self.assertFalse(self.view.creating)
        self.assertTrue(self.closes(dialog))
        again = self.sheet(self.api.save(name="Starter two", mods=[PRIMAL]))
        again.confirm_button.click()
        self.assertEqual(again.created, NEW_ID, "and the next try works")

    def test_while_a_create_is_really_on_its_way_the_sheet_waits_for_its_answer(self):
        self.social.answer = False
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        dialog.confirm_button.click()
        self.assertTrue(dialog.busy)
        self.assertFalse(self.closes(dialog), "its answer comes first")
        self.social.pending.pop()(None, "That name isn’t allowed.", "invalid_request")
        self.idle(dialog)
        self.assertTrue(self.closes(dialog))


class DraftKept(q26.WorldCase):
    sheet = q26.QuickSheet.sheet

    def half_done(self):
        """A New world left half done: a name, a map, PvP, a list of his (linked) and a crew name."""
        self.mine = self.api.save(name="My pack", mods=[S_PLUS, TELEPORTERS])
        self.view.name_field.setText("Half done")
        self.view.tiles["Ragnarok"].setChecked(True)
        self.use(self.mine)
        self.view.pve.setChecked(False)
        self.picker.follow.setChecked(False)
        self.view.crew_name.setText("Night shift")
        self.assertEqual(self.picker.list_link(), (self.mine.id, self.mine.revision, "pinned"))
        return self.view.draft

    def same(self, before):
        view = self.view
        self.assertEqual(view.draft, before)
        self.assertEqual((view.name_field.text(), view.pve.isChecked(), view.crew_name.text()),
                         ("Half done", False, "Night shift"))
        self.assertTrue(view.tiles["Ragnarok"].isChecked())
        self.assertEqual([mod[0] for mod in self.picker.value()], [S_PLUS.id, TELEPORTERS.id])
        self.assertEqual(self.picker.list_link(), (self.mine.id, self.mine.revision, "pinned"),
                         "still linked to his list, as he had switched it")
        self.assertEqual(self.note(), "Mods from My pack")
        self.assertFalse(view.creating)
        self.assertIsNone(view.quick_kept)

    def test_the_sheet_says_the_unfinished_new_world_is_kept(self):
        other = self.api.save(name="Starter", mods=[PRIMAL])
        self.assertIsNone(self.sheet(other).kept_note, "nothing to keep: no line")
        self.half_done()
        dialog = self.sheet(other)
        self.assertEqual(dialog.kept_note.text.text(), "Your unfinished New world will be kept.")

    def test_a_refused_quick_create_leaves_the_draft_as_it_was(self):
        before = self.half_done()
        self.social.replies["worlds/create"] = (None, "That name isn’t allowed.", "invalid_request")
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        dialog.confirm_button.click()
        self.assertIn("That name isn’t allowed.", dialog.status.text.text())
        (body,) = self.creates()
        self.assertEqual(body["name"], "Starter", "the short sheet's world was the one sent")
        self.same(before)

    def test_a_problem_before_anything_is_sent_leaves_the_draft_as_it_was(self):
        before = self.half_done()
        bad = self.api.save(name="Rates", kind="settings", settings=Settings(q26.RATES_INI, "", None))
        dialog = self.sheet(bad)
        with mock.patch("sharever_connect.ini_safety.profile_problem",
                        return_value=("GameUserSettings.ini", "remote_url", "PanelURL")):
            dialog.confirm_button.click()
        self.assertEqual(self.creates(), [])
        self.assertTrue(dialog.status.text.text())
        self.same(before)

    def test_a_crash_leaves_the_draft_as_it_was(self):
        before = self.half_done()
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        with mock.patch.object(self.view, "prefill", side_effect=RuntimeError("boom")), \
                self.assertLogs("sharever_connect.views.quick_world", "ERROR"):
            dialog.confirm_button.click()
        self.same(before)

    def test_the_draft_is_there_again_after_the_world_was_made(self):
        before = self.half_done()
        full = self.api.save(name="Starter", mods=[PRIMAL])
        dialog = self.sheet(full)
        dialog.confirm_button.click()
        self.assertEqual(dialog.created, NEW_ID)
        (body,) = self.creates()
        self.assertEqual((body["name"], body["mapId"], [mod["id"] for mod in body["mods"]]),
                         ("Starter", "TheIsland", [PRIMAL.id]), "nothing of the draft leaked into the new world")
        self.assertEqual(self.server.worlds[NEW_ID]["modlistId"], full.id)
        self.same(before)
        self.assertIn("World created", [toast[0] for toast in self.harness.toasts])

    def test_without_a_draft_new_world_is_fresh_afterwards(self):
        dialog = self.sheet(self.api.save(name="Starter", mods=[PRIMAL]))
        dialog.confirm_button.click()
        self.assertEqual(dialog.created, NEW_ID)
        self.assertFalse(self.view.draft.touched())
        self.assertIsNone(self.view.quick_kept)


class FollowSwitch(q26.WorldCase):
    sheet = q26.QuickSheet.sheet

    def test_a_list_of_his_shows_the_switch_on_with_its_words(self):
        full = self.api.save(name="Starter", mods=[PRIMAL])
        dialog = self.sheet(full)
        self.assertIsNotNone(dialog.follow)
        self.assertTrue(dialog.follow.isChecked(), "as New world's own switch for a list of his")
        self.assertEqual(dialog.follow.focusPolicy(), Qt.FocusPolicy.NoFocus)
        words = [made.text() for made in dialog.findChildren(QLabel)]
        self.assertIn("Follow updates to this list", words)
        self.assertTrue(any(mark.tip_text.startswith("On: the world takes this list’s changes at its next start.")
                            for mark in dialog.findChildren(Hint)))
        dialog.confirm_button.click()
        self.assertEqual(self.server.worlds[NEW_ID]["modlistSync"], "follow")

    def test_switched_off_the_world_is_pinned(self):
        full = self.api.save(name="Starter", mods=[PRIMAL])
        dialog = self.sheet(full)
        dialog.follow.setChecked(False)
        dialog.confirm_button.click()
        self.assertEqual(self.server.worlds[NEW_ID]["modlistId"], full.id)
        self.assertEqual(self.server.worlds[NEW_ID]["modlistSync"], "pinned")

    def test_someone_elses_list_is_off_until_he_switches_it_on(self):
        theirs = self.followed(name="Bence’s pack", mods=[S_PLUS])
        dialog = self.sheet(self.api.get(theirs.id))
        self.assertFalse(dialog.follow.isChecked(), "pinned by default")
        dialog.follow.setChecked(True)
        dialog.confirm_button.click()
        self.assertEqual(self.server.worlds[NEW_ID]["modlistSync"], "follow")

    def test_a_settings_profile_has_nothing_to_follow(self):
        full = self.api.save(name="Rates", kind="settings", settings=Settings(q26.RATES_INI, "", None))
        dialog = self.sheet(full)
        self.assertIsNone(dialog.follow)
        self.assertIsNone(dialog.follows())

    def test_more_options_takes_the_switch_along(self):
        full = self.api.save(name="Starter", mods=[PRIMAL])
        dialog = self.sheet(full)
        dialog.follow.setChecked(False)
        dialog.more.click()
        self.assertFalse(self.picker.follow.isChecked())
        self.assertEqual(self.picker.list_link(), (full.id, full.revision, "pinned"))


# 7, 8: Mod Doctor's saved result ----------------------------------------------------------------------------
class DoctorSavedTimes(doctor_tests.DoctorTestCase):
    answer = q26.DoctorSaved.answer

    def test_an_older_servers_cached_answer_is_a_saved_result_without_the_replys_time(self):
        panel = self.doctor()
        result = self.answer(panel)   # ai "cached", no fromCache, no checks
        self.assertIsNone(result.from_cache)
        self.assertTrue(panel.saved)
        self.assertFalse(panel.saved_row.isHidden())
        self.assertEqual(panel.saved_line.text(), "Saved result", "no time when the server sent none")
        self.assertEqual(panel.ai_at, "")
        self.assertNotIn("AI checked", panel.meta.text())

    def test_with_a_checks_time_it_says_when_the_ai_really_ran(self):
        panel = self.doctor()
        self.answer(panel, checks={"quick": "2026-12-23T09:00:00Z"})
        self.assertTrue(panel.saved)
        self.assertEqual(panel.saved_line.text(), f"Saved result · checked {mods_ai.ago('2026-12-23T09:00:00Z')}")

    def test_a_cached_answer_never_shows_the_replys_time_whatever_from_cache_says(self):
        panel = self.doctor()
        self.answer(panel, fromCache=False)
        self.assertFalse(panel.saved, "the server said it isn't a stored one")
        self.assertEqual(panel.ai_at, "")
        self.assertNotIn("AI checked", panel.meta.text())

    def test_a_used_answer_without_from_cache_keeps_todays_words(self):
        panel = self.doctor()
        result = self.answer(panel, ai="used")
        self.assertFalse(panel.saved)
        self.assertEqual(panel.ai_at, result.checked_at)
        self.assertIn("AI checked", panel.meta.text(), "a server that sends no times for its checks")

    def test_a_rules_only_run_takes_the_saved_line_and_the_ai_time_away(self):
        panel = self.doctor()
        self.answer(panel, fromCache=True, checks={"quick": "2026-12-23T09:00:00Z"})
        self.assertTrue(panel.saved and panel.ai_at)
        self.assertTrue(panel.run(False, False))
        self.assertEqual(panel.result.ai, "skipped")
        self.assertEqual((panel.saved, panel.saved_deep, panel.ai_at), (False, False, ""))
        self.assertTrue(panel.saved_row.isHidden())
        self.assertNotIn("AI checked", panel.meta.text())
        self.assertFalse(panel.check_again(), "nothing stored on screen to check again")

    def test_check_again_coming_back_unavailable_clears_them_too(self):
        panel = self.doctor()
        self.answer(panel, fromCache=True, checks={"deep": "2026-12-23T10:00:00Z"})
        panel.saved_deep = True
        self.answer(panel, ai="unavailable", aiReason="provider_error")
        self.assertEqual((panel.saved, panel.saved_deep, panel.ai_at), (False, False, ""))
        self.assertTrue(panel.saved_row.isHidden())
        self.assertNotIn("AI checked", panel.meta.text())
        self.assertIn("rules check below is complete", panel.notice.text())

    def test_a_used_answer_after_an_unavailable_one_is_timed_again(self):
        panel = self.doctor()
        self.answer(panel, ai="unavailable", aiReason="provider_error")
        self.answer(panel, ai="used", checks={"quick": "2026-12-23T11:00:00Z"})
        self.assertEqual(panel.ai_at, "2026-12-23T11:00:00Z")
        self.assertIn("Quick check", panel.ran.text())


# 9: no Next after the last page -----------------------------------------------------------------------------
class NoNextAfterTheLastPage(pager_tests.PagerBase):
    def test_stepping_back_from_an_empty_page_leaves_next_off(self):
        self.server.catalog = search_catalog(45)
        self.server.search_total = 72   # three pages by the total; the mods fill two
        real = ws.browse_view

        def says_more(workshop, *args, **kwargs):
            found = real(workshop, *args, **kwargs)
            if found is not None and found.view == 2:
                found = replace(found, has_next=True)   # a server that says more follow its last page
            return found

        with mock.patch.object(ws, "browse_view", says_more):
            self.open()
            results, pager = self.results, self.results.pager
            self.turn(self.number(3).click)
            self.assertEqual(results.view_page, 2, "the last page that has mods")
            self.assertEqual(results.end_view, 2)
            self.assertFalse(results.has_next)
            self.assertFalse(pager.next.isEnabled(), "no Next into the empty page again")
            self.assertEqual(pager.shown_numbers(), [1, 2])
            results.show_pager()
            self.assertFalse(pager.next.isEnabled())
            self.assertEqual(results.footer.text(), "That’s all · 45 mods")
            self.turn(self.number(1).click)
            self.assertTrue(pager.next.isEnabled())
            self.turn(pager.next.click)
            self.assertEqual(results.view_page, 2)
            self.assertFalse(pager.next.isEnabled(), "and not when the last page is opened again")


# 10: the wheel, one picture a notch -------------------------------------------------------------------------
class WheelNotches(gallery_tests.GalleryBase):
    viewer = gallery_tests.TheViewer.viewer

    @staticmethod
    def turn(viewer, delta, across=False):
        spot = QPointF(viewer.picture_rect().center())
        QApplication.sendEvent(viewer, QWheelEvent(
            spot, QPointF(viewer.mapToGlobal(spot.toPoint())), QPoint(), QPoint(delta, 0) if across else
            QPoint(0, delta), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False))

    def test_a_touchpad_swipe_steps_once_per_notch(self):
        _sheet, viewer = self.viewer(8, 2)
        for _ in range(7):
            self.turn(viewer, -15)
        self.assertEqual(viewer.counter.text(), "3 / 8", "105 units: not a notch yet")
        self.turn(viewer, -15)
        self.assertEqual(viewer.counter.text(), "4 / 8", "120 units: one picture")
        for _ in range(16):
            self.turn(viewer, -15)
        self.assertEqual(viewer.counter.text(), "6 / 8", "a long swipe: two more, not sixteen")
        for _ in range(8):
            self.turn(viewer, 15, across=True)
        self.assertEqual(viewer.counter.text(), "5 / 8", "sideways counts the same")

    def test_turning_back_starts_from_nothing(self):
        _sheet, viewer = self.viewer(8, 2)
        self.turn(viewer, -100)
        self.turn(viewer, 100)
        self.assertEqual(viewer.counter.text(), "3 / 8", "neither way made a notch")
        self.turn(viewer, 20)
        self.assertEqual(viewer.counter.text(), "2 / 8", "100 + 20 back: one picture back")

    def test_a_mouse_wheel_is_one_picture_a_notch_and_two_for_a_double_one(self):
        _sheet, viewer = self.viewer(8, 2)
        self.turn(viewer, -120)
        self.assertEqual(viewer.counter.text(), "4 / 8")
        self.turn(viewer, -240)
        self.assertEqual(viewer.counter.text(), "6 / 8")
        self.turn(viewer, 120)
        self.assertEqual(viewer.counter.text(), "5 / 8")
        self.assertEqual(viewer.turned, 0)


# 11: a refused PC profile leaves the list link --------------------------------------------------------------
class RefusedProfileKeepsTheList(q26.WorldCase):
    @staticmethod
    def choice():
        profile = profiles.Profile(kind="world", name="Old server", mods=((PRIMAL.id, "Primal Fear", True),))
        return mod_picker.ListChoice("pc:old.json", "Old server", "world", 1, where="pc", profile=profile)

    def test_a_world_profile_the_host_refuses_changes_nothing(self):
        mine = self.api.save(name="My pack", mods=[S_PLUS, TELEPORTERS])
        self.use(mine)
        link = self.picker.list_link()
        self.assertEqual(link, (mine.id, mine.revision, "follow"))
        before = self.view.draft
        with mock.patch("sharever_connect.ini_safety.profile_problem",
                        return_value=("GameUserSettings.ini", "remote_url", "PanelURL")):
            self.picker.use_choice(self.choice())
        self.assertEqual(len(self.dialogs), 1, "the refusal was said")
        self.assertEqual(self.view.draft, before)
        self.assertEqual(self.picker.list_link(), link, "the world still has its list")
        self.assertEqual(self.note(), "Mods from My pack")
        self.assertFalse(self.picker.follow_row.isHidden())

    def test_a_profile_that_is_taken_ends_the_link(self):
        mine = self.api.save(name="My pack", mods=[S_PLUS, TELEPORTERS])
        self.use(mine)
        self.picker.use_choice(self.choice())
        self.assertIsNone(self.picker.list_link())
        self.assertIsNone(self.picker.from_list)
        self.assertEqual([mod[0] for mod in self.view.draft.mods], [PRIMAL.id])
        self.assertEqual(self.note(), "Mods and settings from Old server")

    def test_a_mod_list_from_this_pc_ends_the_link_too(self):
        mine = self.api.save(name="My pack", mods=[S_PLUS, TELEPORTERS])
        self.use(mine)
        profile = profiles.Profile(kind="mods", name="Kept here", mods=((S_PLUS.id, "S+", True),
                                                                        (TELEPORTERS.id, "Teleporters", True)))
        self.picker.use_choice(mod_picker.ListChoice("pc:kept.json", "Kept here", "mods", 2, where="pc",
                                                     profile=profile))
        self.assertIsNone(self.picker.list_link(), "the same mods, but from a profile on this PC: never linked")
        self.assertEqual(self.note(), "Mods from Kept here")


if __name__ == "__main__":
    unittest.main()
