"""build26, what the owner couldn't find on Mods and in New world: Import in the page's head, "New world with this
list" in Use in a world, Mod settings from a list's page and from New world's mod rows, one grey line on what each
kind holds, and a world made from a list of his with its settings. Against the local fake of sharever.app; no
dialog blocks and nothing reaches the network."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from sharever_connect import ark_profiles as profiles
from sharever_connect import background
from sharever_connect.components import Dialog
from sharever_connect.mods_api import ModEntry, Settings
from sharever_connect.views import (mods_community, mods_dialogs, mods_import, mods_kinds, mods_list_settings,
                                    mods_page, mods_parts, profiles_view)
from sharever_connect.views.common import NEW_WORLD
from tests.test_create_world import FakeSocial, Harness
from tests.test_mods_page import PRIMAL, S_PLUS, WORLD, Base, Features, now

TELEPORTERS = ModEntry("889745138", "Awesome Teleporters!")
SPYGLASS = ModEntry("1404697612", "Awesome SpyGlass!")
PROFILE_INI = "[ServerSettings]\nXPMultiplier=3.0\n\n[AwesomeTeleporters]\nTeleportCooldown=30\nAllowFindDinos=1\n"
HELP = ("Mod list: just the mods, in load order.",
        "World profile: mods, settings and map for a whole world.",
        "Settings profile: game settings only, no mods.")


class ModsHead(Base):
    def test_import_is_in_the_pages_head_with_an_icon_and_a_word(self):
        control = self.view.import_any
        self.assertEqual(control.text(), "Import")
        self.assertFalse(control.icon().isNull())
        self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertTrue(control.isVisibleTo(self.view))
        self.view.show_tab("mine")
        self.assertTrue(control.isVisibleTo(self.view), "from every tab")
        control.click()
        self.assertIsInstance(self.dialogs[-1], mods_import.ImportSource)

    def test_import_a_list_says_what_its_file_choice_takes(self):
        titles = {key: title for key, title, _detail in mods_dialogs.IMPORT_CHOICES}
        self.assertEqual(titles["file"], "A ZIP, INI files or a Connect profile")
        self.assertNotIn("sharever.world file", titles["file"])

    def test_the_import_flow_ends_in_a_new_list_that_opens(self):
        folder = Path(__file__).resolve().parent / "fixtures" / "ragnarok_pf16"
        patcher = mock.patch.object(mods_import, "read_later", now)
        patcher.start()
        self.addCleanup(patcher.stop)

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, mods_import.ImportSource):
                dialog.pick("folder")
                dialog.choose.click()
                dialog.confirm_button.click()
                return Dialog.DialogCode.Accepted if dialog.profile is not None else 0
            if isinstance(dialog, mods_import.ImportPreview):
                dialog.save_list.click()
            return 0
        self.fake_exec = run
        from sharever_connect.views.mods_import import open_import
        provider = SimpleNamespace(lookup=lambda ids: {})
        with mock.patch("sharever_connect.workshop_search.provider", lambda: provider):
            preview = open_import(self.view, pickers={"folder": lambda parent: [str(folder)]})
        self.assertEqual(preview.made, "mods")
        (item,) = self.server.lists.values()
        self.assertEqual(len(item["mods"]), 16)
        self.assertIsNotNone(self.view.screen, "the new list opens")
        self.assertEqual(len(self.view.screen.draft), 16)


class KindHelp(Base):
    def test_the_three_lines_are_the_same_everywhere(self):
        self.assertEqual(mods_parts.KIND_HELP, dict(zip(("mods", "world", "settings"), HELP)))

    def test_community_says_it_under_its_kind_tabs(self):
        panel = self.view.panels["community"]
        self.assertIsInstance(panel, mods_community.CommunityPanel)
        self.assertEqual(panel.kind_help.text(), " ".join(HELP), "All: each of the three")
        for key, words in zip(("mods", "world", "settings"), HELP):
            panel.pick_kind(key)
            self.assertEqual(panel.kind_help.text(), words)
        panel.clear_filters()
        self.assertEqual(panel.kind_help.text(), " ".join(HELP))
        self.assertEqual(panel.kind_help.property("role"), "small")

    def test_share_is_on_every_card_in_my_lists_whatever_the_kind(self):
        self.api.save(name="Mods only", mods=[S_PLUS])
        self.api.save(name="Whole world", kind="world", mods=[PRIMAL], settings=Settings(PROFILE_INI, "", None))
        self.api.save(name="Rates", kind="settings", settings=Settings(PROFILE_INI, "", None))
        self.view.show_tab("mine")
        self.view.toggle_profiles()
        cards = self.view.cards["mine"]
        self.assertEqual(sorted(card.item.kind for card in cards), ["mods", "settings", "world"])
        for card in cards:
            shares = [b for b in card.findChildren(QPushButton) if b.text() == "Share"]
            self.assertEqual(len(shares), 1, card.item.kind)
            self.assertTrue(shares[0].isVisibleTo(card), card.item.kind)


class UseInANewWorld(Base):
    def dialog(self, full, new_world=None, worlds=None):
        if worlds is not None:
            self.view.model._worlds = lambda: worlds
        kind = mods_dialogs.UseInWorld if full.kind == "mods" else mods_kinds.UseProfileInWorld
        return kind(self.view, self.view.model, full, self.view.toast, new_world=new_world)

    def test_new_world_with_this_list_is_the_first_choice(self):
        full = self.api.save(name="Starter", mods=[S_PLUS, PRIMAL])
        made = []
        dialog = self.dialog(full, made.append)
        rows = [row for row in dialog.findChildren(mods_parts.ChoiceRow)]
        self.assertIs(rows[0], dialog.new_row, "above the worlds")
        self.assertTrue(dialog.new_row.accessibleName().startswith(mods_dialogs.NEW_WORLD_ROW))
        self.assertFalse(dialog.new_row.isChecked(), "nothing is chosen for him")
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.new_row.click()
        self.assertEqual(dialog.confirm_button.text(), "New world with this list")
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertFalse(dialog.world_rows[WORLD].isChecked())
        dialog.confirm_button.click()
        self.assertEqual(made, [full])
        self.assertEqual(self.site.calls, [], "no world is touched")
        # Picking a world afterwards is the old path
        dialog = self.dialog(full, made.append)
        dialog.world_rows[WORLD].click()
        self.assertEqual(dialog.confirm_button.text(), "Use in Primal Sunday")

    def test_with_no_world_it_is_the_only_choice(self):
        full = self.api.save(name="Starter", mods=[S_PLUS])
        made = []
        dialog = self.dialog(full, made.append, worlds=[])
        self.assertEqual(dialog.findChildren(mods_parts.ChoiceRow), [dialog.new_row])
        self.assertTrue(dialog.new_row.isChecked())
        self.assertEqual(dialog.confirm_button.text(), "New world with this list")
        dialog.confirm_button.click()
        self.assertEqual(made, [full])
        # Without a New world to open (a page standing alone), it says where to make one, as before
        dialog = self.dialog(full, None, worlds=[])
        self.assertIsNone(dialog.new_row)

    def test_a_profile_gets_the_same_choice(self):
        full = self.api.save(name="Whole world", kind="world", mods=[PRIMAL],
                             settings=Settings(PROFILE_INI, "", "Ragnarok"))
        made = []
        dialog = self.dialog(full, made.append)
        self.assertIs(dialog.findChildren(mods_parts.ChoiceRow)[0], dialog.new_row)
        dialog.new_row.click()
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.confirm_button.click()
        self.assertEqual(made, [full])
        dialog = self.dialog(full, made.append, worlds=[])
        self.assertTrue(dialog.new_row.isChecked())
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_the_page_hands_new_world_the_list(self):
        full = self.api.save(name="Starter", mods=[S_PLUS])
        self.view.use_in_world(full)
        self.assertIsNone(self.dialogs[-1].new_row, "no New world page here")
        got = []
        create = SimpleNamespace(start_from_list=lambda item: got.append(item) or True,
                                 start_from_profile=lambda profile: got.append(profile) or True)
        self.ctx.window = SimpleNamespace(views=[None] * NEW_WORLD + [create])
        self.view.use_in_world(full)
        dialog = self.dialogs[-1]
        dialog.new_row.click()
        dialog.confirm_button.click()
        self.assertEqual(got, [full])
        profile = profiles.Profile(mods=((S_PLUS.id, "S+", True),))
        self.assertTrue(self.view.new_world_from(profile))
        self.assertIs(got[-1], profile)


class ListModSettings(Base):
    def open(self, **save):
        made = self.api.save(**save)
        self.view.model.load("mine")
        self.view.open_list(made)
        return made, self.view.screen

    def accepting(self, change=None):
        def run(dialog):
            self.dialogs.append(dialog)
            if change is not None and isinstance(dialog, profiles_view.ModFieldsDialog):
                change(dialog)
            return Dialog.DialogCode.Accepted
        self.fake_exec = run

    def test_mods_with_a_form_get_mod_settings_a_word_not_an_icon(self):
        _made, screen = self.open(name="Starter", mods=[S_PLUS, TELEPORTERS, SPYGLASS])
        for entry in (TELEPORTERS, SPYGLASS):
            control = screen.rows[entry.id].mod_settings
            self.assertEqual(control.text(), "Mod settings")
            self.assertFalse(control.icon().isNull())
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
            self.assertTrue(control.isVisibleTo(screen))
        self.assertTrue(screen.settings_link.isHidden(), "a mod list has no settings to go to")

    def test_a_world_profile_edits_the_mods_section_in_its_ini_text(self):
        made, screen = self.open(name="Whole world", kind="world", mods=[S_PLUS, TELEPORTERS],
                                 settings=Settings(PROFILE_INI, "", "Ragnarok"))
        self.assertFalse(screen.settings_link.isHidden())
        self.assertEqual(screen.settings_link.link.text(), "Settings for this list")
        self.assertTrue(mods_list_settings.show_settings(screen))
        self.assertFalse(screen.dirty())
        seen = []

        def change(dialog):
            seen.append(dict(dialog.values))
            dialog.controls["TeleportCooldown"].setValue(90)
            dialog.controls["AllowCorpseFinder"].setChecked(not dialog.controls["AllowCorpseFinder"].isChecked())
        self.accepting(change)
        screen.rows[TELEPORTERS.id].mod_settings.click()
        self.assertEqual(seen, [{"TeleportCooldown": "30", "AllowFindDinos": "1"}], "the form reads the section")
        text = screen.settings_card.texts["ini"].toPlainText()
        values = profiles.section_values(text, "AwesomeTeleporters")
        self.assertEqual(values["TeleportCooldown"], "90")
        self.assertEqual(values["AllowFindDinos"], "1", "an untouched line keeps its form")
        self.assertIn(values["AllowCorpseFinder"], ("0", "1"), "a new line, in the mod's own 0/1 form")
        self.assertEqual(profiles.section_values(text, "ServerSettings"), {"XPMultiplier": "3.0"})
        self.assertTrue(text.startswith("[ServerSettings]\nXPMultiplier=3.0\n\n[AwesomeTeleporters]\n"))
        self.assertTrue(screen.dirty(), "Save changes shows")
        screen.save_changes()
        saved = self.server.lists[made.id]["settings"]["ini"]
        self.assertEqual(profiles.section_values(saved, "AwesomeTeleporters")["TeleportCooldown"], "90")

    def test_a_mod_with_no_section_yet_gets_one_at_the_end(self):
        _made, screen = self.open(name="Whole world", kind="world", mods=[SPYGLASS],
                                  settings=Settings("[ServerSettings]\nXPMultiplier=3.0\n", "", None))
        self.accepting(lambda dialog: dialog.controls["AllowOutline"].setChecked(
            not dialog.controls["AllowOutline"].isChecked()))
        screen.rows[SPYGLASS.id].mod_settings.click()
        text = screen.settings_card.texts["ini"].toPlainText()
        self.assertIn("\n[AwesomeSpyGlass]\nAllowOutline=", text)
        self.assertEqual(profiles.section_values(text, "ServerSettings"), {"XPMultiplier": "3.0"})

    def test_a_settings_profile_asks_which_mod(self):
        _made, screen = self.open(name="Rates", kind="settings", settings=Settings(PROFILE_INI, "", None))
        self.assertFalse(screen.settings_link.mods.isHidden())
        self.assertEqual(screen.settings_link.mods.text(), "Mod settings")

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, profiles_view.ModFieldsDialog):
                dialog.controls["TeleportCooldown"].setValue(45)
                return Dialog.DialogCode.Accepted
            choices = [b for b in dialog.findChildren(QPushButton) if b.text().startswith("Awesome Teleporters")]
            self.assertEqual(choices[0].text(), "Awesome Teleporters! · 2 set")
            choices[0].click()
            return Dialog.DialogCode.Accepted
        self.fake_exec = run
        screen.settings_link.mods.click()
        text = screen.settings_card.texts["ini"].toPlainText()
        self.assertEqual(profiles.section_values(text, "AwesomeTeleporters")["TeleportCooldown"], "45")

    def test_someone_elses_profile_is_not_changed(self):
        made, code = self.friends_list()
        item = self.server.lists[made.id]
        item.update(kind="world", mods=[TELEPORTERS.to_json()], settings={"ini": PROFILE_INI, "gameIni": ""})
        item["history"][item["revision"]] = {"description": "", "mods": item["mods"], "settings": item["settings"]}
        self.api.follow(share_code=code)
        self.view.model.load("following")
        self.view.open_list(next(i for i in self.view.model.lists["following"].lists if i.id == made.id))
        screen = self.view.screen
        self.accepting(lambda dialog: dialog.controls["TeleportCooldown"].setValue(90))
        screen.rows[TELEPORTERS.id].mod_settings.click()
        # quick26: never theirs, and no dead end either. The edit lands in his own copy, "<name> · with
        # settings"; the original keeps its settings and its version.
        self.assertEqual(screen.settings_card.texts["ini"].toPlainText(), PROFILE_INI)
        self.assertEqual(item["settings"]["ini"], PROFILE_INI)
        copy = self.view.screen
        self.assertIsNot(copy, screen)
        self.assertEqual((copy.name, copy.kind, copy.mine), (f"{made.name} · with settings", "world", True))
        self.assertEqual([entry.id for entry in copy.draft], [TELEPORTERS.id])
        text = copy.settings_card.texts["ini"].toPlainText()
        self.assertEqual(profiles.section_values(text, "AwesomeTeleporters")["TeleportCooldown"], "90")
        self.assertEqual(profiles.section_values(text, "ServerSettings"), {"XPMultiplier": "3.0"},
                         "the copy starts from the settings the original has")


class NewWorldFromAList(unittest.TestCase):
    """New world's side: a list from "Use one of my lists" or from Mods goes in with its settings and is linked."""

    def setUp(self):
        from sharever_connect.views import mod_picker
        from tests.fake_mods_server import FakeModsServer
        from sharever_connect import mods_api
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        for target in (mods_page, background):
            patcher = mock.patch.object(target, "read_later", now)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.dialogs = []
        patcher = mock.patch.object(Dialog, "exec", lambda dialog: self.run_dialog(dialog))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.run_dialog = lambda dialog: self.dialogs.append(dialog) or 0
        self.server = FakeModsServer()
        self.api = mods_api.ModsApi(self.server.post)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        social = FakeSocial()
        social.features = Features()
        social.client = SimpleNamespace(mods_post=self.server.post)
        self.social = social
        self.harness = Harness.__new__(Harness)
        self.library = profiles.Library(Path(self.folder.name) / "profiles")
        with mock.patch("sharever_connect.views.create_world.CreateWorldView.library", lambda view: self.library):
            Harness.__init__(self.harness, social)
        self.view = self.harness.view
        self.view.library = lambda: self.library
        self.addCleanup(self.view.deleteLater)
        self.picker = self.view.mod_picker
        self.mod_picker = mod_picker

    def test_the_row_is_first_in_the_mods_card_and_the_old_dropdown_is_gone(self):
        self.assertEqual(self.picker.layout().indexOf(self.picker.list_row), 0)
        self.assertFalse(hasattr(self.picker, "list_choice"))
        self.assertEqual(self.picker.list_line.text(), "Lists you make under Mods show up here.")
        self.assertTrue(self.view.profiles_button.isHidden(), "no empty My profiles to walk into")
        self.assertEqual(self.view.profiles_button.text(), "Profiles on this PC")

    def test_a_list_made_meanwhile_is_there_when_how_it_plays_opens(self):
        made = self.api.save(name="Primal Fear Ragnarok Edition", mods=[PRIMAL, S_PLUS])
        self.assertNotIn(made.id, self.picker.choice_rows)
        self.view.show_step(1)
        self.assertIn(made.id, self.picker.choice_rows)

    def test_a_world_profile_brings_its_mods_settings_and_map_and_is_linked(self):
        made = self.api.save(name="Whole world", kind="world", mods=[PRIMAL, TELEPORTERS],
                             settings=Settings(PROFILE_INI, "[/script/shootergame.shootergamemode]\n"
                                               "BabyMatureSpeedMultiplier=10.0\n", "Ragnarok"))
        self.view.show_step(1)
        self.picker.choice_rows[made.id].use.click()
        draft = self.view.draft
        self.assertEqual([mod[0] for mod in draft.mods], [PRIMAL.id, TELEPORTERS.id])
        self.assertEqual(draft.map_name, "Ragnarok")
        self.assertEqual(dict(draft.edits)["XPMultiplier"], 3.0)
        self.assertEqual(dict(draft.edits)["BabyMatureSpeedMultiplier"], 10.0)
        self.assertEqual(dict(draft.sections)["AwesomeTeleporters"], (("TeleportCooldown", "30"),
                                                                    ("AllowFindDinos", "1")))
        self.assertEqual(self.picker.list_link(), (made.id, made.revision, "follow"))
        self.assertEqual(self.picker.list_note.text.text(), "Mods from Whole world · Settings from Whole world",
                         "quick26: both sources are named")
        self.assertFalse(self.view.mod_settings_card.isHidden())
        world_id = "11111111-2222-4333-8444-555555555555"
        self.assertTrue(self.view.link_list(world_id))
        self.assertEqual(self.server.worlds[world_id]["modlistSync"], "follow")

    def test_a_settings_profile_changes_the_settings_and_leaves_the_mods(self):
        rates = self.api.save(name="Rates", kind="settings", settings=Settings(PROFILE_INI, "", None))
        self.picker.set_mods(((S_PLUS.id, "S+", True),))
        self.view.show_step(1)
        self.picker.choice_rows[rates.id].use.click()
        self.assertEqual([mod[0] for mod in self.view.draft.mods], [S_PLUS.id])
        self.assertEqual(dict(self.view.draft.edits)["XPMultiplier"], 3.0)
        self.assertIsNone(self.picker.list_link())

    def test_mod_rows_with_a_form_open_mod_settings_right_there(self):
        made = self.api.save(name="Starter", mods=[S_PLUS, TELEPORTERS])
        self.view.show_step(1)
        self.picker.choice_rows[made.id].use.click()
        # quick26 Part D: every row has Mod settings; a mod without a form asks for one (tests/test_quick26.py)
        self.assertEqual(self.picker.row_of[S_PLUS.id].mod_settings.text(), "Mod settings")
        control = self.picker.row_of[TELEPORTERS.id].mod_settings
        self.assertEqual(control.text(), "Mod settings")
        self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)

        def run(dialog):
            self.dialogs.append(dialog)
            dialog.controls["TeleportCooldown"].setValue(75)
            return Dialog.DialogCode.Accepted
        self.run_dialog = run
        control.click()
        self.assertIsInstance(self.dialogs[-1], profiles_view.ModFieldsDialog)
        self.assertEqual(dict(dict(self.view.draft.sections)["AwesomeTeleporters"])["TeleportCooldown"], "75")
        self.assertIsNotNone(self.picker.list_link(), "the mods are still the list's")
        # ...and the rows stay his to change
        self.picker.row_of[S_PLUS.id].switch.setChecked(False)
        self.assertFalse(self.view.draft.mods[0][2])
        self.picker.row_of[TELEPORTERS.id].up.click()
        self.assertEqual(self.view.draft.mods[0][0], TELEPORTERS.id)
        self.assertEqual(self.picker.changed_note.text.text(), "Changed from Starter: this world won’t follow it")

    def test_new_world_with_this_list_from_mods_opens_it_applied_and_linked(self):
        full = self.api.save(name="Starter", mods=[PRIMAL, S_PLUS])
        self.assertTrue(self.view.start_from_list(full))
        self.assertEqual(self.harness.opened, [NEW_WORLD])
        self.assertEqual(self.view.step, 0)
        self.assertEqual([mod[0] for mod in self.view.draft.mods], [PRIMAL.id, S_PLUS.id])
        self.assertEqual(self.picker.list_link(), (full.id, full.revision, "follow"))
        self.assertTrue(self.view.mods_card.expanded, "the mods are in sight on How it plays")
        self.view.reset()
        self.assertIsNone(self.picker.list_link())
        self.assertEqual(self.picker.list_note.text.text(), "")

    def test_a_profile_on_this_pc_is_in_the_same_row_and_the_button_only_manages_files(self):
        self.library.save(profiles.Profile(mods=((S_PLUS.id, "S+", True),),
                                           settings=(("XPMultiplier", "4.0"),)), "world", "Kept here")
        self.view.show_step(1)
        row = next(row for key, row in self.picker.choice_rows.items() if key.startswith("pc:"))
        self.assertEqual(row.tag.text.text(), "On this PC")
        self.assertFalse(self.view.profiles_button.isHidden(), "there is something to manage now")
        row.use.click()
        self.assertEqual([mod[0] for mod in self.view.draft.mods], [S_PLUS.id])
        self.assertEqual(dict(self.view.draft.edits)["XPMultiplier"], 4.0)
        self.assertIsNone(self.picker.list_link())


if __name__ == "__main__":
    unittest.main()
