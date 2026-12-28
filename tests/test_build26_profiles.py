"""build26, second round: where a world's setup, a settings profile and a world profile are shared and published
from; a profile's settings in the settings editor with View as INI; the map picked, not typed; Mod settings for
every mod (a request where Connect has no form yet); a mod list's settings copy; and a row's name from the lookup
that gave its picture. Against the local fakes; no dialog blocks and nothing reaches the network."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLineEdit, QMenu

from sharever_connect import ark_profiles as profiles
from sharever_connect import background, reports
from sharever_connect import workshop_search as ws
from sharever_connect.components import Dialog
from sharever_connect.mods_api import ModEntry, Settings
from sharever_connect.report_client import ReportsClient
from sharever_connect.views import mods_dialogs, mods_kinds, mods_list_settings, profiles_view, world_share
from sharever_connect.views.settings_board import SettingsEditor
from sharever_connect.views.settings_editor import REMOVED
from tests import test_build26_mods as round_one
from tests.test_mods_page import PRIMAL, S_PLUS, WORLD, Base, now

TELEPORTERS = ModEntry("889745138", "Awesome Teleporters!")
SUPER = "1999447172"
INI = "[ServerSettings]\nXPMultiplier=3.0\n\n[AwesomeTeleporters]\nTeleportCooldown=30\n"
GAME_INI = "[/script/shootergame.shootergamemode]\nBabyMatureSpeedMultiplier=10.0\n"
REPLY = {"worldId": WORLD, "name": "Primal Sunday", "mapId": "Ragnarok", "revision": 3, "role": "owner",
         "settings": {"XPMultiplier": 3.0, "ServerPassword": "hunter2"},
         "iniOverrides": "[AwesomeTeleporters]\nTeleportCooldown=30\nServerAdminPassword=hunter2\n",
         "gameIniOverrides": GAME_INI, "mods": [S_PLUS.to_json(), PRIMAL.to_json()]}


class WorldSetup(Base):
    """World page, More: Share this world's setup, as a mod list, a settings profile or a world profile."""

    def share(self, kind, publish=True):
        self.world_calls = []

        def call(path, body, then, action):
            self.world_calls.append((path, dict(body)))
            then(dict(REPLY), None, None)
            return True

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, world_share.SetupDialog):
                dialog.rows[kind].click()
                return Dialog.DialogCode.Accepted
            if isinstance(dialog, mods_dialogs.ShareDialog) and publish:
                self.assertTrue(dialog.publish.isVisibleTo(dialog) or not dialog.isVisible())
                dialog.publish.click()
            return 0
        self.fake_exec = run
        started = world_share.share_setup(self.view, self.ctx, call, lambda *a: self.toasts.append(a[:2]), WORLD,
                                          "Primal Sunday", model=self.view.model)
        self.assertTrue(started)
        (item,) = [item for item in self.server.lists.values() if item["kind"] == kind]
        return item

    def test_three_choices_each_with_one_plain_line(self):
        dialog = world_share.SetupDialog(self.view, "Primal Sunday")
        self.assertEqual([(key, row.title.text(), row.detail.text()) for key, row in dialog.rows.items()],
                         [("mods", "Mods only", "A mod list: this world’s mods, in load order."),
                          ("settings", "Settings only", "A settings profile: this world’s game settings, no mods."),
                          ("world", "Mods + settings + map", "A world profile: everything for a world like this "
                                                             "one.")])
        self.assertEqual(dialog.confirm_button.text(), "Save and share")
        self.assertEqual(len(self.server.lists), 0, "nothing is saved before a choice")

    def test_mods_only_becomes_a_mod_list_and_is_published(self):
        item = self.share("mods")
        self.assertEqual(self.world_calls, [("worlds/get", {"worldId": WORLD})])
        self.assertEqual([entry["id"] for entry in item["mods"]], [S_PLUS.id, PRIMAL.id])
        self.assertFalse(item.get("settings"))
        save = next(body for path, body in self.server.calls if path == "modlists/save")
        self.assertEqual((save["kind"], save["name"]), ("mods", "Primal Sunday"))
        self.assertNotIn("id", save, "a new list, never one saved over")
        self.assertIsInstance(self.dialogs[-1], mods_dialogs.ShareDialog)
        self.assertEqual(item["visibility"], "public", "Publish to Community works for a mod list")

    def test_settings_only_becomes_a_settings_profile_and_is_published(self):
        item = self.share("settings")
        self.assertEqual(item["mods"], [])
        ini = item["settings"]["ini"]
        self.assertEqual(profiles.section_values(ini, "ServerSettings")["XPMultiplier"], "3.0")
        self.assertEqual(profiles.section_values(ini, "AwesomeTeleporters"), {"TeleportCooldown": "30"})
        self.assertIn("BabyMatureSpeedMultiplier=10.0", item["settings"]["gameIni"])
        self.assertNotIn("hunter2", str(item["settings"]), "passwords never leave the PC")
        self.assertFalse(item["settings"].get("mapId"), "a settings profile has no map")
        self.assertEqual(item["visibility"], "public", "Publish to Community works for a settings profile")

    def test_everything_becomes_a_world_profile_and_is_published(self):
        item = self.share("world")
        self.assertEqual([entry["id"] for entry in item["mods"]], [S_PLUS.id, PRIMAL.id])
        self.assertEqual(item["settings"]["mapId"], "Ragnarok")
        self.assertIn("XPMultiplier=3.0", item["settings"]["ini"])
        self.assertNotIn("hunter2", str(item["settings"]))
        self.assertEqual(item["visibility"], "public", "Publish to Community works for a world profile")

    def test_it_stays_private_until_published(self):
        item = self.share("world", publish=False)
        self.assertEqual(item["visibility"], "private")
        self.assertIn(("World profile saved", "Primal Sunday is in My lists, under Mods."), self.toasts)

    def test_a_world_without_mods_has_no_mod_list_to_share(self):
        def call(path, body, then, action):
            then(dict(REPLY, mods=[]), None, None)
            return True
        self.fake_exec = lambda dialog: (dialog.rows["mods"].click(), Dialog.DialogCode.Accepted)[1]
        toasts = []
        world_share.share_setup(self.view, self.ctx, call, lambda *a: toasts.append(a[:2]), WORLD, "Primal Sunday",
                                model=self.view.model)
        self.assertEqual(toasts, [("The setup wasn’t shared", world_share.NO_MODS)])
        self.assertEqual(len(self.server.lists), 0)

    def test_before_shared_lists_are_live_nothing_is_asked(self):
        self.features.live = False
        toasts = []
        self.assertFalse(world_share.share_setup(self.view, self.ctx, None, lambda *a: toasts.append(a[:2]), WORLD,
                                                 "Primal Sunday", model=self.view.model))
        self.assertEqual(toasts, [("Not on Sharever yet", world_share.NOT_LIVE)])
        self.assertEqual(self.dialogs, [])

    def test_the_more_menu_has_it_for_a_world_on_sharever_only(self):
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        web = SimpleNamespace(source=lambda: ("web", {"worldId": WORLD, "name": "Primal Sunday"}), ctx=self.ctx,
                              window=lambda: self.view, world_menu=SimpleNamespace(call=None, toast=None))
        action = world_share.add_to_menu(menu, web)
        self.assertEqual(action.text(), "Share this world’s setup")
        self.assertFalse(action.icon().isNull())
        local = SimpleNamespace(source=lambda: ("local", SimpleNamespace(studio=False, title="Mine")))
        self.assertIsNone(world_share.add_to_menu(menu, local))
        self.assertEqual(len(menu.actions()), 1)


class NewKinds(Base):
    def test_new_offers_the_three_kinds_each_with_its_own_line(self):
        dialog = mods_dialogs.NewListDialog(self.view, "New list", "Create")
        self.assertEqual([(key, row.title.text(), row.detail.text()) for key, row in dialog.kinds.items()],
                         [("mods", "Mod list", "Just the mods, in load order."),
                          ("world", "World profile", "Mods, settings and map for a whole world."),
                          ("settings", "Settings profile", "Game settings only, no mods.")])
        for row in dialog.kinds.values():
            self.assertTrue(row.detail.isHidden())
            self.assertEqual(row.why.tip_text, row.detail.text(), "behind the ?")
        dialog.field.setText("Rates")
        dialog.kinds["settings"].click()
        self.assertEqual(dialog.value(), ("Rates", "settings"))


class SaveAsAProfile(unittest.TestCase):
    """Save as a profile is the world's now (build27: New world's own button is gone): Share this world's setup, in
    the world page's More menu, keeps what New world sent, as each of the three kinds, and it is at hand for the
    next world at once."""

    def setUp(self):
        round_one.NewWorldFromAList.setUp(self)
        self.toasts = []

    def save(self, kind, name):
        """The world as sharever.app has it once created: just what New world sent."""
        from sharever_connect.views.create_world import request_body
        from sharever_connect.views.mods_page import ModsModel
        body = request_body(self.view.draft)
        self.assertTrue({"mapId", "settings"} <= set(body))

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, world_share.SetupDialog):
                dialog.rows[kind].click()
                return Dialog.DialogCode.Accepted
            return 0
        self.run_dialog = run
        world_share.share_setup(self.view, self.view.ctx, lambda _path, _body, then, _action: then({"mods": [], **body}, None) or True,
                                lambda *words: self.toasts.append(words[:2]), WORLD, name,
                                model=ModsModel(self.view.ctx, worlds=lambda: []))

    def test_each_kind_goes_to_the_account_and_shows_under_start_from_one_of_your_lists(self):
        self.picker.set_mods(((S_PLUS.id, "S+", True),))
        self.view.change(edits=(("XPMultiplier", 3.0),), map_name="Ragnarok")
        for kind, name in (("world", "Whole"), ("settings", "Rates"), ("mods", "Just mods")):
            self.save(kind, name)
        by_kind = {item["kind"]: item for item in self.server.lists.values()}
        self.assertEqual(sorted(by_kind), ["mods", "settings", "world"])
        self.assertEqual(by_kind["world"]["settings"]["mapId"], "Ragnarok")
        self.assertIn("XPMultiplier=3", by_kind["world"]["settings"]["ini"])
        self.assertEqual([entry["id"] for entry in by_kind["world"]["mods"]], [S_PLUS.id])
        self.assertEqual(by_kind["settings"]["mods"], [])
        self.assertFalse(by_kind["mods"].get("settings"))
        self.assertEqual(self.library.entries(), [], "one library: nothing is also kept on this PC")
        self.view.show_part("play")
        for item in by_kind.values():
            self.view.choose_list(item["kind"])
            self.assertIn(item["id"], self.picker.choice_rows, "at hand under Start from one of your lists at once")
        self.assertEqual(self.toasts[-1][0], "Mod list saved")

    def test_a_mod_list_without_mods_is_refused_in_words(self):
        self.save("mods", "Nothing")
        self.assertEqual(self.server.lists, {})
        self.assertEqual(self.toasts, [("The setup wasn’t shared", world_share.NO_MODS)])

    def test_before_shared_lists_are_live_it_says_so(self):
        self.social.features.live = False
        self.save("world", "Kept here")
        self.assertEqual(self.server.lists, {})
        self.assertEqual(self.toasts, [("Not on Sharever yet", world_share.NOT_LIVE)])

class ProfileSettings(Base):
    """A profile's Settings card: the map picker, the settings editor, View as INI."""

    def card(self, settings, editable=True, kind="world"):
        card = mods_kinds.SettingsCard(kind, settings, editable=editable)
        self.addCleanup(card.deleteLater)
        card.resize(900, 900)
        self.changes = []
        card.changed.connect(lambda: self.changes.append(card.value()))
        return card

    def test_the_map_is_picked_from_pictures_with_any_map_first(self):
        card = self.card(Settings(INI, "", "Ragnarok"))
        self.assertEqual(card.findChildren(QLineEdit, options=Qt.FindChildOption.FindDirectChildrenOnly), [],
                         "no text field for the map")
        self.assertNotIsInstance(card.map, QLineEdit)
        self.assertEqual(card.map.name.text(), "Ragnarok")
        self.assertEqual(card.map.change.text(), "Change map")
        self.assertFalse(card.map.change.icon().isNull())
        card.map.change.click()
        ids = list(card.map.tiles)
        self.assertEqual(ids[0], "", "Any map first: a profile needs no map")
        self.assertEqual(card.map.tiles[""].text(), "Any map")
        from sharever_connect.ark_worlds import MAPS
        from sharever_connect.map_tiles import MapTile, map_names
        self.assertEqual([card.map.tiles[map_id].text() for map_id in ids[1:]],
                         [name for name in map_names() if any(value[0] == name for value in MAPS.values())],
                         "the maps New world offers, in its order")
        self.assertTrue(all(isinstance(tile, MapTile) and map_id in MAPS for map_id, tile in card.map.tiles.items()
                            if map_id))
        self.assertTrue(card.map.tiles["Ragnarok"].isChecked())
        card.map.tiles["ScorchedEarth_P"].click()
        self.assertEqual(card.value().map_id, "ScorchedEarth_P", "Sharever's map id is what is kept")
        self.assertEqual(card.map.name.text(), MAPS["ScorchedEarth_P"][0])
        card.map.tiles[""].click()
        self.assertIsNone(card.value().map_id)
        self.assertEqual(card.map.name.text(), "Any map")
        self.assertFalse(card.map.note.isHidden())
        self.assertEqual(len(self.changes), 2)

    def test_an_unknown_map_id_keeps_its_id_and_shows_a_warning(self):
        card = self.card(Settings("", "", "Olympus_P"))
        self.assertEqual(card.map.name.text(), "Unknown map (Olympus_P)")
        self.assertFalse(card.map.warning.isHidden())
        self.assertEqual(card.map.warning.text(), mods_kinds.UNKNOWN_MAP_LINE)
        self.assertEqual(card.map.warning.property("role"), "warning-small")
        self.assertEqual(card.value().map_id, "Olympus_P", "kept until another is chosen")
        self.assertEqual(self.changes, [])
        card.map.change.click()
        card.map.tiles["Ragnarok"].click()
        self.assertTrue(card.map.warning.isHidden())
        self.assertEqual(card.value().map_id, "Ragnarok")

    def test_someone_elses_profile_shows_the_map_without_a_picker(self):
        card = self.card(Settings(INI, "", "Ragnarok"), editable=False)
        self.assertTrue(card.map.change.isHidden())
        card.map.toggle()
        self.assertIsNone(card.map.grid)
        self.assertIsNone(card.editor)
        self.assertIn(": 3\n", card.summary.text())
        self.assertIn("1 other INI line", card.summary.text())
        card.view_ini.click()
        self.assertTrue(card.texts["ini"].isReadOnly())

    def test_a_settings_profile_has_no_map(self):
        card = self.card(Settings(INI, "", None), kind="settings")
        self.assertTrue(card.map.isHidden())
        self.assertIsNone(card.value().map_id)

    def test_settings_show_in_the_settings_editor_and_ini_is_a_second_view(self):
        card = self.card(Settings(INI, GAME_INI, "Ragnarok"))
        self.assertIsInstance(card.editor, SettingsEditor)
        self.assertFalse(card.form.isHidden())
        self.assertTrue(card.ini_box.isHidden(), "no raw INI text before it is asked for")
        # The editor starts from what the profile holds (a row's reset goes back to the saved value); nothing
        # is an edit yet, and everything else starts at the game's default.
        self.assertEqual(card.editor.base, {"XPMultiplier": 3.0, "BabyMatureSpeedMultiplier": 10.0})
        self.assertEqual(card.editor.edits, {})
        self.assertEqual(card.editor.row(card.editor.catalog.settings["XPMultiplier"]).box.value(), 3.0)
        self.assertEqual(card.editor.map_id, "Ragnarok")
        self.assertEqual((card.view_ini.text(), card.view_ini.focusPolicy()), ("View as INI", Qt.FocusPolicy.NoFocus))
        self.assertFalse(card.view_ini.icon().isNull())
        card.view_ini.click()
        self.assertFalse(card.ini_box.isHidden())
        self.assertTrue(card.form.isHidden())
        self.assertEqual(card.view_ini.text(), "Back to settings")
        self.assertEqual(card.texts["ini"].toPlainText(), INI, "the INI text is what the profile holds")
        card.view_ini.click()
        self.assertTrue(card.ini_box.isHidden())

    def test_a_change_in_the_editor_is_written_into_the_ini_text_it_belongs_to(self):
        card = self.card(Settings(INI, GAME_INI, None))
        card.editor.take("XPMultiplier", 5.0)
        self.assertEqual(profiles.section_values(card.value().ini, "ServerSettings"), {"XPMultiplier": "5"})
        self.assertEqual(profiles.section_values(card.value().ini, "AwesomeTeleporters"), {"TeleportCooldown": "30"},
                         "a mod’s lines stay as they are")
        card.editor.take("TamingSpeedMultiplier", 4.0)
        self.assertEqual(profiles.section_values(card.value().ini, "ServerSettings")["TamingSpeedMultiplier"], "4")
        card.editor.take("BabyMatureSpeedMultiplier", REMOVED)   # its field emptied: its line goes
        self.assertNotIn("BabyMatureSpeedMultiplier", card.value().game_ini)
        self.assertEqual(len(self.changes), 3, "each one says the page has changes to save")
        card.editor.take("BabyMatureSpeedMultiplier", None)   # back to where it started: the saved line
        self.assertEqual(profiles.section_values(card.value().game_ini, "/script/shootergame.shootergamemode"),
                         {"BabyMatureSpeedMultiplier": "10"})

    def test_ini_typed_by_hand_shows_in_the_editor_afterwards(self):
        card = self.card(Settings(INI, "", None))
        card.view_ini.click()
        card.texts["ini"].setPlainText("[ServerSettings]\nXPMultiplier=7.0\nTamingSpeedMultiplier=2.5\n")
        card.view_ini.click()
        self.assertEqual(card.editor.edits, {"XPMultiplier": 7.0, "TamingSpeedMultiplier": 2.5})
        self.assertEqual(card.value().ini, "[ServerSettings]\nXPMultiplier=7.0\nTamingSpeedMultiplier=2.5\n",
                         "showing it changes nothing")

    def test_saving_a_profile_from_its_page_keeps_the_editors_change(self):
        made = self.api.save(name="Whole world", kind="world", mods=[S_PLUS], settings=Settings(INI, "", "Ragnarok"))
        self.view.model.load("mine")
        self.view.open_list(made)
        screen = self.view.screen
        self.assertFalse(screen.dirty())
        screen.settings_card.editor.take("XPMultiplier", 6.0)
        self.assertTrue(screen.dirty())
        screen.save_changes()
        saved = self.server.lists[made.id]["settings"]
        self.assertEqual(profiles.section_values(saved["ini"], "ServerSettings"), {"XPMultiplier": "6"})
        self.assertEqual(saved["mapId"], "Ragnarok")

    def test_no_other_field_in_these_screens_takes_a_fixed_set_of_values_as_text(self):
        """The sweep: every text field left in the list and profile screens is a name, a note, a search, a code
        or INI text."""
        made = self.api.save(name="Whole world", kind="world", mods=[S_PLUS], settings=Settings(INI, "", "Ragnarok"))
        self.view.model.load("mine")
        self.view.open_list(made)
        names = sorted(field.accessibleName() or field.placeholderText()
                       for field in self.view.screen.findChildren(QLineEdit) if field.objectName() != "qt_spinbox_lineedit")
        self.assertEqual([name for name in names if "map" in name.casefold()], [])


class ModSettingsForEveryMod(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(background, "read_later", now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.sent = []
        client = ReportsClient(SimpleNamespace(), None)
        client.post = lambda path, body, timeout=0: self.sent.append((path, dict(body))) or {"reportId": "rep_123456"}
        self.ctx.reports = reports.Reports(reports.ReportStore(Path(self.folder.name) / "reports.json"), client,
                                           "0.5.0")

    def open(self, **save):
        made = self.api.save(**save)
        self.view.model.load("mine")
        self.view.open_list(made)
        return made, self.view.screen

    def test_every_mod_row_has_mod_settings_a_word(self):
        _made, screen = self.open(name="Starter", mods=[S_PLUS, TELEPORTERS])
        for entry in (S_PLUS, TELEPORTERS):
            control = screen.rows[entry.id].mod_settings
            self.assertEqual(control.text(), "Settings")
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertTrue(screen.rows[TELEPORTERS.id].mod_settings.isVisibleTo(screen))
        row = screen.rows[S_PLUS.id]
        self.assertFalse(row.mod_settings.isVisibleTo(screen), "nothing to set in Connect: no button that says so")
        row.show_more()
        self.assertIn("Ask for settings", [action.text() for action in row.menu.actions()])

    def test_a_mod_without_a_form_says_so_and_one_click_requests_it(self):
        made, screen = self.open(name="Whole world", kind="world", mods=[S_PLUS, TELEPORTERS],
                                 settings=Settings(INI, "", None))

        def run(dialog):
            self.dialogs.append(dialog)
            return Dialog.DialogCode.Accepted
        self.fake_exec = run
        screen.rows[S_PLUS.id].mod_settings.click()
        dialog = self.dialogs[-1]
        self.assertIn("Easy settings for this mod aren’t ready yet", self.texts(dialog))
        self.assertEqual(dialog.confirm_button.text(), "Request easy settings")
        self.assertEqual(dialog.note.text(), "", "the note is optional")
        ((path, body),) = self.sent
        self.assertEqual(path, "reports/create")
        self.assertEqual(body["text"].splitlines(),
                         ["[Mod settings request]", "Wanted: easy settings for a mod",
                          "Mod: Structures Plus (S+)", f"Workshop ID: {S_PLUS.id}", "Asked from: World profile"])
        self.assertEqual(sorted(body), ["appVersion", "clientReportId", "expected", "os", "text", "uploads"],
                         "the report’s own fields: no diagnostics, nothing naming who asks")
        self.assertEqual(body["uploads"], [])
        self.assertEqual(self.toasts[-1][0], "Request sent")
        self.assertEqual(len(self.server.lists), 1, "asking makes and changes no list")
        self.assertFalse(screen.dirty())

    def test_the_note_goes_along_in_one_line(self):
        _made, screen = self.open(name="Starter", mods=[S_PLUS])

        def run(dialog):
            self.dialogs.append(dialog)
            dialog.note.setText("  the stack sizes\nplease ")
            return Dialog.DialogCode.Accepted
        self.fake_exec = run
        screen.rows[S_PLUS.id].mod_settings.click()
        lines = self.sent[0][1]["text"].splitlines()
        self.assertEqual(lines[-2:], ["Asked from: Mod list", "Note: the stack sizes please"])
        self.assertEqual(len(self.server.lists), 1, "a mod list isn’t copied for a mod without a form")

    def test_closing_the_sheet_sends_nothing(self):
        _made, screen = self.open(name="Starter", mods=[S_PLUS])
        screen.rows[S_PLUS.id].mod_settings.click()
        self.assertEqual(self.sent, [])

    def test_without_reports_the_button_is_off_and_says_why(self):
        self.ctx.reports = None
        _made, screen = self.open(name="Starter", mods=[S_PLUS])
        self.fake_exec = lambda dialog: self.dialogs.append(dialog) or Dialog.DialogCode.Accepted
        screen.rows[S_PLUS.id].mod_settings.click()
        self.assertFalse(self.dialogs[-1].confirm_button.isEnabled())
        self.assertIn(mods_list_settings.NO_REPORTS, self.texts(self.dialogs[-1]))
        self.assertEqual(self.sent, [])

    def test_a_supported_mod_has_request_more_settings_in_its_form(self):
        _made, screen = self.open(name="Whole world", kind="world", mods=[TELEPORTERS],
                                  settings=Settings(INI, "", None))

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, profiles_view.ModFieldsDialog):
                self.assertEqual(dialog.request_more.text(), "Request more settings")
                self.assertFalse(dialog.request_more.icon().isNull())
                dialog.request_more.click()
                self.assertFalse(dialog.request_more.isEnabled(), "once is enough")
            return 0
        self.fake_exec = run
        screen.rows[TELEPORTERS.id].mod_settings.click()
        self.assertEqual(self.sent[0][1]["text"].splitlines(),
                         ["[Mod settings request]", "Wanted: more settings for a mod", "Mod: Awesome Teleporters!",
                          f"Workshop ID: {TELEPORTERS.id}", "Asked from: World profile"])

    def test_a_request_kept_on_this_pc_says_so(self):
        self.ctx.reports.client = None
        _made, screen = self.open(name="Starter", mods=[S_PLUS])
        self.fake_exec = lambda dialog: self.dialogs.append(dialog) or Dialog.DialogCode.Accepted
        screen.rows[S_PLUS.id].mod_settings.click()
        self.assertEqual(self.toasts[-1][0], "Request saved on this PC")


class ModListSettingsCopy(Base):
    """Mod settings on a plain mod list: no question, a world profile copy opens at the mod's form."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(background, "read_later", now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def press(self, change=None):
        made = self.api.save(name="Starter", mods=[S_PLUS, TELEPORTERS, PRIMAL])
        self.view.model.load("mine")
        self.view.open_list(made)
        before = dict(self.server.lists[made.id], mods=list(self.server.lists[made.id]["mods"]))
        self.server.calls.clear()
        self.forms = []

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, profiles_view.ModFieldsDialog):
                self.forms.append((dialog.info.name, self.view.screen.kind, self.view.screen.name))
                if change is not None:
                    change(dialog)
                    return Dialog.DialogCode.Accepted
            return 0
        self.fake_exec = run
        self.view.screen.rows[TELEPORTERS.id].mod_settings.click()
        return made, before

    def test_one_press_makes_the_copy_and_opens_it_at_that_mods_settings(self):
        made, before = self.press()
        self.assertEqual(len(self.dialogs), 1, "no dialog step before the form")
        self.assertEqual(self.forms, [("Awesome Teleporters!", "world", "Starter · with settings")])
        copy = next(item for item in self.server.lists.values() if item["id"] != made.id)
        self.assertEqual((copy["kind"], copy["name"]), ("world", "Starter · with settings"))
        self.assertEqual([entry["id"] for entry in copy["mods"]], [S_PLUS.id, TELEPORTERS.id, PRIMAL.id],
                         "the same mods in the same order")
        screen = self.view.screen
        self.assertEqual(screen.full.id, copy["id"])
        self.assertEqual(screen.note.text.text(), "Saved as a world profile; your mod list stays as it is")
        self.assertFalse(screen.note.isHidden())
        self.assertIn("Saved as a world profile; your mod list stays as it is", [title for title, _ in self.toasts])

    def test_the_mod_list_itself_is_never_saved_or_changed(self):
        made, before = self.press(lambda dialog: dialog.controls["TeleportCooldown"].setValue(90))
        saves = [body for path, body in self.server.calls if path == "modlists/save"]
        self.assertEqual(len(saves), 1)
        self.assertTrue(all(body.get("id") != made.id and body.get("modlistId") != made.id for body in saves),
                        "no modlists/save goes to the mod list’s id")
        self.assertNotIn(made.id, str(saves))
        after = self.server.lists[made.id]
        self.assertEqual(after["mods"], before["mods"], "its mods and their order are untouched")
        self.assertEqual((after["revision"], after["kind"], after["name"]),
                         (before["revision"], "mods", "Starter"))
        self.assertFalse(after.get("settings"))
        text = self.view.screen.settings_card.texts["ini"].toPlainText()
        self.assertEqual(profiles.section_values(text, "AwesomeTeleporters")["TeleportCooldown"], "90")
        self.assertTrue(self.view.screen.dirty(), "the copy shows Save changes for the form’s values")

    def test_pressing_again_opens_the_copy_made_before(self):
        made, _before = self.press()
        self.view.close_list()
        self.view.model.load("mine")
        self.view.open_list(next(item for item in self.view.model.lists["mine"].lists if item.id == made.id))
        self.view.screen.rows[TELEPORTERS.id].mod_settings.click()
        self.assertEqual(len(self.server.lists), 2, "one copy, not one per press")
        self.assertEqual(self.view.screen.name, "Starter · with settings")


class RowNames(Base):
    """Row 9 said "Workshop item 1999447172" beside its own picture and size."""

    def setUp(self):
        super().setUp()
        with ws._titles_lock:
            ws._titles.pop(SUPER, None)
        self.addCleanup(lambda: ws._titles.pop(SUPER, None))

    def test_the_lookup_that_gives_the_picture_remembers_the_name(self):
        workshop = ws.ServerWorkshop(lambda *a, **k: None)
        answer = {"items": [{"id": SUPER, "found": True, "appMatches": True, "banned": False,
                             "title": "Super Structures", "previewUrl": "https://steamuserimages-a.akamaihd.net/x.jpg"}]}
        self.assertEqual(ws.known_title(SUPER), "")
        with mock.patch.object(workshop, "_ask", return_value=answer):
            workshop.previews([SUPER])
        self.assertEqual(ws.known_title(SUPER), "Super Structures")

    def test_a_row_takes_its_name_when_its_picture_arrives(self):
        asked = []
        self.pictures.want_ids.side_effect = lambda owner, ids, side, ratio, done, previews=None: \
            asked.append(done) or True
        made = self.api.save(name="Starter", mods=[S_PLUS, ModEntry(SUPER, "")])
        self.view.model.load("mine")
        self.view.open_list(made)
        row = self.view.screen.rows[SUPER]
        self.assertEqual(row.title.text(), f"Mod {SUPER}", "nothing is known of it yet")
        ws.remember_titles({SUPER: "Super Structures"})   # what the picture's lookup read
        asked[0](SUPER, QPixmap(40, 40))
        self.assertEqual(row.title.text(), "Super Structures")
        self.assertEqual(row.details.accessibleName(), "Details: Super Structures")
        self.assertFalse(self.view.screen.dirty(), "a name arriving is no change to save")

    def test_a_row_takes_its_name_from_the_answer_that_gave_its_size(self):
        from sharever_connect.client_mods import ModInfo
        made = self.api.save(name="Starter", mods=[S_PLUS, ModEntry(SUPER, "")])
        self.ctx.client_mods = SimpleNamespace(
            engine=None, details={}, fetch=lambda ids: {SUPER: ModInfo(SUPER, "Super Structures", 5 * 1024**2)})
        with mock.patch("sharever_connect.views.mods_list.read_later", now):
            self.view.model.load("mine")
            self.view.open_list(made)
        row = self.view.screen.rows[SUPER]
        self.assertEqual(row.title.text(), "Super Structures")
        self.assertIn("MB", row.toolTip())


if __name__ == "__main__":
    unittest.main()
