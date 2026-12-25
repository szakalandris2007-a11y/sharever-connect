"""Plan M1 on screen: New world imports a server's settings through one review, keeps only the groups the player
uses, undoes it, saves and reuses profiles, and never sends INI lines before Sharever's server can store them."""

import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect import ark_profiles as profiles
from sharever_connect.components import Dialog
from sharever_connect.views import profiles_view
from sharever_connect.views.create_world import draft_profile, request_body
from tests.test_create_world import FakeSocial, Harness

HERE = Path(__file__).resolve().parent
GUS = (HERE / "fixtures_ragnarok_profile_gus.ini").read_text(encoding="utf-8")
GAME = (HERE / "fixtures_ragnarok_profile_game.ini").read_text(encoding="utf-8")


def sample_zip(folder):
    path = Path(folder) / "Ragnarok-Primal-Fear-ASE.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("GameUserSettings.ini", GUS)
        archive.writestr("Game.ini", GAME)
    return path


def accept_all(dialog):
    return Dialog.DialogCode.Accepted


class ProfilesViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.harness = Harness(FakeSocial())
        self.view = self.harness.view
        # Gone after the test: a New world left alive kept building rows and settings while later tests
        # measured how free the UI thread is (test_receive_latency, 167 ms in the release gate).
        self.addCleanup(self.view.deleteLater)
        self.view.library = lambda: profiles.Library(Path(self.folder.name) / "profiles")
        self.view.say_problem = lambda text: self.problems.append(text)
        self.problems = []
        self.reviews = []

    def import_sample(self, keep=None, use=True):
        self.view.show_part("play")
        self.view.import_path(sample_zip(self.folder.name))
        panel = self.view.reviewing
        self.reviews.append(panel)
        if keep is not None:
            for row in panel.rows:
                row.choice.set_kept(row.group.key in keep)
        if use:
            self.view.go_on()
        return panel

    def test_importing_a_server_zip_fills_the_draft(self):
        self.import_sample()
        draft = self.view.draft
        self.assertEqual(draft.map_name, "The Island", "a ZIP names no map")
        self.assertEqual(len(draft.mods), 11)
        self.assertEqual(len(draft.resources), 10)
        self.assertEqual(sum(len(pairs) for _s, pairs in draft.sections), 21)
        imported = dict(profiles.read("x.zip", sample_zip(self.folder.name).read_bytes()).settings)
        made = dict(draft_profile(draft).settings)
        from sharever_connect.ark_catalog import catalog, typed_value
        known = catalog().settings
        for key, text in imported.items():
            self.assertIn(key, made)
            self.assertEqual(typed_value(known[key], made[key]), typed_value(known[key], text), key)
        self.assertFalse(self.view.mod_settings_card.isHidden())
        self.assertEqual(self.view.mod_settings_card.summary.text(), "21 values in 5 mods")
        self.assertEqual(len(self.view.mod_picker.mods), 11)
        self.assertIn("Settings imported", [t[0] for t in self.harness.toasts])

    def test_the_review_is_a_page_of_the_flow_that_says_what_the_world_gets(self):
        panel = self.import_sample(use=False)
        view = self.view
        self.assertTrue(view.form.isHidden() and not view.review_page.isHidden(), "a page in the flow, not a window")
        self.assertEqual(view.title.text(), "Review import")
        self.assertEqual((view.back_button.text(), view.back_link.text()), ("Back", "New world"))
        self.assertIn("Uses 33 settings and 11 mods.", panel.words.text())
        self.assertIn(profiles.GATED, panel.words.text())
        self.assertEqual(view.create_button.text(), "Use everything")
        panel.rows[1].choice.set_kept(False)
        self.assertEqual(view.create_button.text(), "Use selected")
        for row in panel.rows:
            row.choice.set_kept(False)
        self.assertFalse(view.create_button.isEnabled())

    def test_back_esc_and_the_link_leave_the_review_without_a_change(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        before = self.view.draft
        for leave in (self.view.go_back, self.view.back_one,
                      lambda: self.view.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                                                Qt.KeyboardModifier.NoModifier))):
            self.import_sample(use=False)
            leave()
            self.assertIsNone(self.view.reviewing)
            self.assertTrue(self.view.review_page.isHidden() and not self.view.form.isHidden())
            self.assertEqual(self.view.title.text(), "New world")
            self.assertEqual(self.view.draft, before)
            self.assertEqual(self.view.back_link.text(), "Worlds")
        self.assertEqual(self.harness.opened, [], "never out of New world")

    def test_only_the_kept_groups_are_used_and_undo_puts_the_draft_back(self):
        before = self.view.draft
        self.import_sample(keep={"mods"})
        self.assertEqual(len(self.view.draft.mods), 11)
        self.assertEqual(self.view.draft.resources, ())
        self.assertEqual(self.view.draft.edits, before.edits)
        undo = next(t for t in self.harness.toasts if t[0] == "Settings imported")[3][1]
        undo()
        self.assertEqual(self.view.draft, before)
        self.assertEqual(self.view.mod_picker.mods, [])
        self.assertTrue(self.view.mod_settings_card.isHidden())

    def test_ini_lines_go_out_only_with_the_server_capability(self):
        self.import_sample()
        body = request_body(self.view.draft)
        self.assertIn("[AwesomeTeleporters]", body["iniOverrides"])
        self.assertIn("HarvestResourceItemAmountClassMultipliers", body["gameIniOverrides"])
        self.assertNotIn("ServerAdminPassword", repr(body))
        from sharever_connect.server_features import ServerFeatures
        features = ServerFeatures(lambda: None)
        self.assertNotIn("iniOverrides", features.outgoing(body), "stripped until the release is confirmed")
        self.assertNotIn("gameIniOverrides", features.outgoing(body))

    def test_a_bad_file_is_said_plainly(self):
        path = Path(self.folder.name) / "notes.txt"
        path.write_text("hello there", encoding="utf-8")
        self.view.import_path(path)
        self.assertEqual(len(self.problems), 1)

    def test_save_a_profile_and_use_it_again(self):
        """From the card at the top of the step: Profiles on this PC only manages the files (build27)."""
        self.import_sample()
        self.view.library().save(draft_profile(self.view.draft), "world", "Ragnarok")
        entries = self.view.library().entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][1].counts()["mods"], 11)
        self.view.undo_to(type(self.view.draft)())
        self.assertEqual(self.view.draft.mods, ())
        self.view.pc_profile_picked(entries[0][1])
        self.assertEqual(len(self.view.draft.mods), 11)
        words = []
        with patch.object(profiles_view.LibraryDialog, "exec",
                          lambda dialog: words.extend(b.text() for b in dialog.findChildren(QPushButton)) or 0):
            self.view.open_library()
        self.assertNotIn("Use", words, "one picker, not two")
        self.assertIn("Export…", words)
        self.assertIn("Delete", words)

    def test_mod_settings_save_into_the_profile_in_their_own_form(self):
        self.import_sample()
        info = profiles.mod_infos()["awesometeleporters"]

        def change(dialog):
            dialog.controls["TeleportCooldown"].setValue(90)
            return Dialog.DialogCode.Accepted
        with patch.object(profiles_view.ModFieldsDialog, "exec", change):
            self.view.configure_mod(info)
        section = dict(dict(self.view.draft.sections)["AwesomeTeleporters"])
        self.assertEqual(section["TeleportCooldown"], "90")
        keys = [k for k, _v in dict(self.view.draft.sections)["AwesomeTeleporters"]]
        self.assertEqual(len(keys), 15, "no line added or lost")

    def test_view_as_ini_is_read_only_and_shows_both_files(self):
        self.import_sample()
        from sharever_connect.views.mods_kinds import SettingsCard, share_parts
        _kind, _mods, settings = share_parts(draft_profile(self.view.draft))
        card = SettingsCard("world", settings)      # the profile's own page under Mods (build27: only there)
        self.addCleanup(card.deleteLater)
        card.view_ini.click()
        gus, game = card.texts.values()
        self.assertTrue(gus.isReadOnly() and game.isReadOnly())
        self.assertIn("[AwesomeSpyGlass]", gus.toPlainText())
        self.assertIn("HarvestResourceItemAmountClassMultipliers", game.toPlainText())


if __name__ == "__main__":
    unittest.main()


class WorldSettingsImportTests(unittest.TestCase):
    """The world's Settings tab: Review import as its sub-page, settings only, kept as changes to save."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tab(self, editable=None):
        from tests.test_world_settings_tab import EDITABLE, FakeSocial as WorldSocial, WORLD
        from sharever_connect.views.world_settings import WorldSettingsTab
        self.social = WorldSocial({"worlds/get": (dict(editable or EDITABLE), None, None),
                                   "worlds/update": ({"revision": 4}, None, None)})
        self.toasts = []
        tab = WorldSettingsTab(("web", {"worldId": WORLD, "mapId": "TheIsland"}), self.social.call,
                               lambda *a: self.toasts.append(a))
        tab.resize(900, 700)
        tab.show()
        self.addCleanup(tab.deleteLater)   # after close (cleanups run last first): nothing of it lives on
        self.addCleanup(tab.close)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        return tab

    def test_import_is_a_sub_page_with_settings_only_and_nothing_sent_until_save(self):
        tab = self.tab()
        self.assertFalse(tab.import_button.isHidden(), "owners can import")
        tab.import_path(sample_zip(self.folder.name))
        panel = tab.reviewing
        self.assertTrue(tab.main.isHidden())
        self.assertFalse(tab.sub.isHidden())
        self.assertTrue(all(row.group.key.startswith("general:") for row in panel.rows))
        self.assertIn("Mods go on the Mods tab", " ".join(panel.notes()))
        calls = len(self.social.calls)
        tab.leave_review(use=True)
        self.assertFalse(tab.main.isHidden())
        self.assertEqual(len(self.social.calls), calls, "no server call before Save changes")
        self.assertEqual(tab.edits["XPMultiplier"], 3.0)
        self.assertNotIn("ServerAdminPassword", tab.edits)
        self.assertEqual(self.toasts[-1][0], "Settings imported")
        tab.save.click()
        path, body = self.social.calls[-1]
        self.assertEqual(path, "worlds/update")
        self.assertNotIn("iniOverrides", body)

    def test_back_leaves_without_a_change(self):
        tab = self.tab()
        tab.import_path(sample_zip(self.folder.name))
        self.assertTrue(tab.back_one())
        self.assertIsNone(tab.reviewing)
        self.assertEqual(tab.edits, {})
        self.assertFalse(tab.back_one())

    def test_someone_who_cannot_edit_sees_no_import(self):
        from tests.test_world_settings_tab import EDITABLE
        tab = self.tab(dict(EDITABLE, role="member", canEdit=False))
        self.assertTrue(tab.import_button.isHidden())
        tab.import_path(sample_zip(self.folder.name))
        self.assertIsNone(tab.reviewing)
