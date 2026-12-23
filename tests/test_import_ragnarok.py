"""Import on the Mods page (build26), with the owner's own pack: Ragnarok + Primal Fear, 16 mods, as ChatGPT put it
together for him: GameUserSettings.ini, Game.ini and a ModID text file.

The ZIP, the folder and the two INI files each give all 16 mods in his order, the five mods' own sections with
every value, and the ten harvest rows one by one. Saved as a world profile, all of it is in the profile's two
texts; as a new world, all of it is in New world's draft. Only the local fake of sharever.app is called, and the
ZIP is built in a temp folder from the fixture's files."""

import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect import ark_profiles as profiles
from sharever_connect import background, mods_api
from sharever_connect.components import Dialog, apply_theme
from sharever_connect.views import mods_dialogs, mods_import, mods_page
from sharever_connect.views.common import NEW_WORLD
from sharever_connect.views.create_world import request_body
from tests.fake_mods_server import FakeModsServer
from tests.test_create_world import FakeSocial, Harness

APP = QApplication.instance() or QApplication([])
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ragnarok_pf16"
GUS_TEXT = (FIXTURE / "GameUserSettings.ini").read_text(encoding="utf-8")
GAME_TEXT = (FIXTURE / "Game.ini").read_text(encoding="utf-8")
ORDER = tuple((FIXTURE / "ModID-k.txt").read_text(encoding="utf-8").strip().split(","))
MOD_SECTIONS = ("PrimalFearExtinctionExpansion", "AwesomeSpyGlass", "DinoStorage2", "AutoEngrams",
                "AwesomeTeleporters")


def fixture_sections():
    """{section: {key: value}} of the five mod sections, read here line by line (not by the engine under test)."""
    found, name = {}, None
    for line in GUS_TEXT.splitlines():
        line = line.strip()
        if line.startswith("["):
            name = line[1:-1]
        elif line and "=" in line and name in MOD_SECTIONS:
            key, value = line.split("=", 1)
            found.setdefault(name, {})[key] = value
    return found


SECTIONS = fixture_sections()
RESOURCES = tuple(line.split("=", 1)[1] for line in GAME_TEXT.splitlines()
                  if line.startswith("HarvestResourceItemAmountClassMultipliers="))


def now(owner, key, work, done):
    done(work())


class Features:
    live = True

    def has(self, name):
        return self.live and name == "modlists"


class Provider:
    def __init__(self, names=None, collections=None):
        self.names, self.collections = dict(names or {}), dict(collections or {})

    def lookup(self, ids):
        return {mod_id: self.names[mod_id] for mod_id in ids if mod_id in self.names}

    def collection(self, collection_id):
        return self.collections.get(collection_id)


class RagnarokImport(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)
        self.assertEqual((len(ORDER), ORDER[0], ORDER[-1]), (16, "839162288", "821530042"))
        self.assertEqual((len(SECTIONS), len(RESOURCES)), (5, 10))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for target in (mods_page, mods_import, mods_dialogs, background):
            patcher = mock.patch.object(target, "read_later", now)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(Dialog, "exec", lambda dialog: 0)   # no dialog ever blocks
        patcher.start()
        self.addCleanup(patcher.stop)

    # The three sources ----------------------------------------------------------------------------------
    def zip_path(self):
        path = self.root / "Ragnarok-Primal-Fear.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for name in ("GameUserSettings.ini", "Game.ini", "ModID-k.txt"):
                archive.write(FIXTURE / name, f"Ragnarok pack/{name}")
        return path

    def folder_path(self):
        """The pack unpacked, its INI files two folders down, as a server keeps them."""
        folder = self.root / "Ragnarok pack"
        config = folder / "ShooterGame" / "Saved" / "Config" / "WindowsServer"
        config.mkdir(parents=True)
        for name in ("GameUserSettings.ini", "Game.ini"):
            shutil.copyfile(FIXTURE / name, config / name)
        shutil.copyfile(FIXTURE / "ModID-k.txt", folder / "ModID-k.txt")
        (folder / "readme.txt").write_text("Start the server once before copying.", encoding="utf-8")
        return folder

    def check(self, profile):
        self.assertEqual(tuple(mod[0] for mod in profile.mods), ORDER, "all 16 mods, in exactly his order")
        self.assertTrue(all(on for _id, _label, on in profile.mods))
        self.assertEqual([name for name, _pairs in profile.sections], list(MOD_SECTIONS))
        for name, pairs in profile.sections:
            self.assertEqual(dict(pairs), SECTIONS[name], name)
            self.assertEqual(len(pairs), len(SECTIONS[name]), name)
        self.assertEqual(profile.resources, RESOURCES, "ten rows, each kept on its own")
        self.assertEqual(len(set(profile.resources)), 10)
        self.assertEqual(profile.kind, "world")
        self.assertEqual(profile.left_out, ())
        self.assertEqual(profile.counts()["settings"], 33)

    def test_the_zip(self):
        profile = profiles.read_paths([self.zip_path()])
        self.check(profile)
        self.assertEqual(profile.source, "Ragnarok-Primal-Fear.zip")

    def test_the_folder(self):
        profile = profiles.read_paths([self.folder_path()])
        self.check(profile)
        self.assertEqual(profile.source, "Ragnarok pack")
        self.check(profiles.read_paths([FIXTURE]))

    def test_the_two_ini_files_in_either_order(self):
        gus, game = FIXTURE / "GameUserSettings.ini", FIXTURE / "Game.ini"
        self.check(profiles.read_paths([gus, game]))
        self.check(profiles.read_paths([game, gus]))
        self.check(profiles.read_paths([game, FIXTURE / "ModID-k.txt", gus]))

    def test_a_modid_file_alone_gives_the_mods(self):
        profile = profiles.read_paths([FIXTURE / "ModID-k.txt"])
        self.assertEqual(tuple(mod[0] for mod in profile.mods), ORDER)
        self.assertEqual(profile.kind, "mods")
        folder = self.root / "only ids"
        folder.mkdir()
        shutil.copyfile(FIXTURE / "ModID-k.txt", folder / "ModIDs.txt")
        self.assertEqual(tuple(mod[0] for mod in profiles.read_paths([folder]).mods), ORDER)

    def test_a_folder_without_settings_says_so_and_big_files_are_refused(self):
        empty = self.root / "empty"
        (empty / "deeper").mkdir(parents=True)
        (empty / "notes.txt").write_text("nothing here", encoding="utf-8")
        with self.assertRaises(profiles.ImportProblem) as caught:
            profiles.read_paths([empty])
        self.assertIn("no Game.ini", str(caught.exception))
        big = self.root / "Game.ini"
        big.write_bytes(b"[x]\n" + b"a=1\n" * (profiles.SAFE_INI_SIZE // 4 + 10))
        with self.assertRaises(profiles.ImportProblem):
            profiles.read_paths([big])
        with self.assertRaises(profiles.ImportProblem):
            profiles.read_paths([self.root / "gone.zip"])

    def test_a_folder_is_only_looked_through_so_far(self):
        wide = self.root / "wide"
        wide.mkdir()
        with mock.patch.object(profiles, "FOLDER_FILES", 5):
            for number in range(8):
                (wide / f"a{number}.log").write_text("x", encoding="utf-8")
            (wide / "zzz").mkdir()
            shutil.copyfile(FIXTURE / "Game.ini", wide / "zzz" / "Game.ini")
            self.assertEqual(profiles.folder_files(wide), [], "past the cap nothing more is opened")
        self.assertEqual([path.name for path in profiles.folder_files(wide)], ["Game.ini"])

    # The source dialog ----------------------------------------------------------------------------------
    def test_import_reads_a_zip_a_folder_files_and_a_collection(self):
        picks = {"zip": lambda parent: [str(self.zip_path())], "folder": lambda parent: [str(FIXTURE)],
                 "files": lambda parent: [str(FIXTURE / "Game.ini"), str(FIXTURE / "GameUserSettings.ini")]}
        provider = Provider({ORDER[0]: "Primal Fear"}, {"2222222222": list(ORDER[:3])})
        dialog = mods_import.ImportSource(None, provider=provider, pickers=picks)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual([row for row in dialog.rows], ["zip", "folder", "files", "collection"])
        self.assertFalse(dialog.confirm_button.isEnabled(), "nothing chosen yet")
        for key in ("zip", "folder", "files"):
            dialog.pick(key)
            dialog.choose.click()
            self.assertTrue(dialog.chosen.text())
            dialog.accept()
            self.check(dialog.profile)
        dialog.pick("collection")
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.link.setText("https://steamcommunity.com/sharedfiles/filedetails/?id=2222222222")
        dialog.accept()
        self.assertEqual([mod[:2] for mod in dialog.profile.mods],
                         [(ORDER[0], "Primal Fear"), (ORDER[1], ""), (ORDER[2], "")])
        self.assertEqual(dialog.profile.kind, "mods")

    def test_a_file_that_cant_be_read_says_so_in_the_dialog(self):
        bad = self.root / "notes.ini"
        bad.write_text("just words", encoding="utf-8")
        dialog = mods_import.ImportSource(None, pickers={"files": lambda parent: [str(bad)]})
        self.addCleanup(dialog.deleteLater)
        dialog.pick("files")
        dialog.choose.click()
        dialog.accept()
        self.assertIsNone(dialog.profile)
        self.assertIn("couldn’t find", dialog.status.text.text())
        self.assertTrue(dialog.confirm_button.isEnabled(), "another try is possible")

    # The preview and its three actions --------------------------------------------------------------------
    def model(self):
        self.server = FakeModsServer()
        self.toasts = []
        ctx = SimpleNamespace(social=SimpleNamespace(features=Features(),
                                                     client=SimpleNamespace(mods_post=self.server.post)))
        return mods_page.ModsModel(ctx, worlds=lambda: [])

    def preview(self, profile=None, **extra):
        profile = profile or profiles.read_paths([self.zip_path()])
        extra.setdefault("lookup", lambda ids: {})
        dialog = mods_import.ImportPreview(None, profile, self.model(), lambda *words: self.toasts.append(words),
                                           **extra)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_the_preview_shows_the_mods_in_order_and_the_counts(self):
        held = []
        with mock.patch.object(mods_import, "read_later", lambda owner, key, work, done: held.append((work, done))):
            dialog = self.preview(lookup=lambda ids: {ORDER[0]: "Primal Fear", ORDER[-1]: "Awesome Something"})
        self.assertEqual(list(dialog.titles), list(ORDER))
        self.assertEqual(dialog.titles[ORDER[1]].text(), f"Workshop item {ORDER[1]}", "its ID while names load")
        work, done = held[0]
        done(work())
        self.assertEqual(dialog.titles[ORDER[0]].text(), "Primal Fear")
        self.assertEqual(dialog.titles[ORDER[-1]].text(), "Awesome Something")
        self.assertEqual(dialog.mods_title.text(), "16 MODS, IN LOAD ORDER")
        words = [line for _glyph, line in dialog.lines]
        self.assertIn("Awesome Teleporters!: 15 mod settings", words)
        self.assertIn("Resources: 10 harvest rows", words)
        self.assertIn("General settings: 33", words)
        self.assertEqual(sum(1 for line in words if "mod setting" in line), 5)
        self.assertEqual(dialog.name.text(), "Ragnarok-Primal-Fear")
        self.assertEqual((dialog.save_list.text(), dialog.save_profile.text(), dialog.confirm_button.text()),
                         ("Save as mod list", "Save as world profile", "Create a world with this"))

    def test_save_as_world_profile_carries_all_of_it_in_the_profiles_texts(self):
        opened = []
        dialog = self.preview(opened=opened.append)
        dialog.name.setText("Ragnarok PF16")
        dialog.save_profile.click()
        (item,) = self.server.lists.values()
        self.assertEqual((item["kind"], item["name"], item["visibility"]), ("world", "Ragnarok PF16", "private"))
        self.assertEqual(tuple(entry["id"] for entry in item["mods"]), ORDER)
        ini, game = item["settings"]["ini"], item["settings"]["gameIni"]
        for name, values in SECTIONS.items():
            self.assertEqual(profiles.section_values(ini, name), values, name)
        self.assertEqual(profiles.section_values(ini, "ServerSettings")["OverrideOfficialDifficulty"], "5.0")
        self.assertNotIn("ActiveMods", ini, "the mods travel as the list's mods")
        rows = [line.split("=", 1)[1] for line in game.splitlines()
                if line.startswith("HarvestResourceItemAmountClassMultipliers=")]
        self.assertEqual(tuple(rows), RESOURCES)
        self.assertIn("BabyMatureSpeedMultiplier=10.0", game)
        # Read back as sharever.app gives it, it is the same import again
        full = mods_api.ModsApi(self.server.post).get(item["id"])
        again = profiles.merge(profiles.read_ini(full.settings.ini, file_name=profiles.GUS),
                               profiles.read_ini(full.settings.game_ini, file_name=profiles.GAME))
        self.assertEqual((again.sections, again.resources), (dialog.profile.sections, dialog.profile.resources))
        self.assertEqual(dialog.made, "world")
        self.assertEqual(opened[0].id, item["id"])
        self.assertEqual(self.toasts[-1][0], "World profile saved")

    def test_save_as_mod_list_keeps_only_the_mods(self):
        dialog = self.preview()
        dialog.save_list.click()
        (item,) = self.server.lists.values()
        self.assertEqual((item["kind"], item["settings"]), ("mods", None))
        self.assertEqual(tuple(entry["id"] for entry in item["mods"]), ORDER)

    def test_a_refusal_stays_in_the_preview(self):
        dialog = self.preview()
        self.server.fail["modlists/save"] = (409, {"error": "limit_reached", "field": "lists"})
        dialog.save_list.click()
        self.assertIsNone(dialog.made)
        self.assertTrue(dialog.status.text.text())
        self.assertTrue(dialog.save_list.isEnabled())

    def test_without_shared_lists_only_the_new_world_is_offered(self):
        dialog = self.preview(new_world=lambda profile: None)
        dialog.model.ctx.social.features.live = False
        dialog.show_state()
        self.assertFalse(dialog.save_list.isEnabled())
        self.assertFalse(dialog.save_profile.isEnabled())
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_create_a_world_with_this_lands_the_same_in_new_worlds_draft(self):
        harness = Harness(FakeSocial())
        view = harness.view
        self.addCleanup(view.deleteLater)
        harness.ctx.window.views = [None, harness.ctx.window.views[1], harness.page] + [None] * 5 + [view]
        self.assertIs(harness.ctx.window.views[NEW_WORLD], view)
        dialog = self.preview(new_world=view.start_from_profile, lookup=lambda ids: {ORDER[0]: "Primal Fear"})
        dialog.confirm_button.click()
        self.assertEqual(dialog.made, "new world")
        draft = view.draft
        self.assertEqual(tuple(mod[0] for mod in draft.mods), ORDER)
        self.assertEqual(draft.mods[0][1], "Primal Fear", "the names the preview found come along")
        self.assertEqual({name: dict(pairs) for name, pairs in draft.sections}, SECTIONS)
        self.assertEqual(draft.resources, RESOURCES)
        self.assertEqual(dict(draft.edits)["OverrideOfficialDifficulty"], 5.0)
        self.assertEqual(dict(draft.edits)["BabyMatureSpeedMultiplier"], 10.0)
        self.assertTrue(draft.pve)
        self.assertEqual(harness.opened, [NEW_WORLD])
        self.assertEqual(view.step, 0, "the world still needs its name and map")
        self.assertEqual([mod[0] for mod in view.mod_picker.value()], list(ORDER), "and the Mods card shows them")
        self.assertFalse(view.mod_settings_card.isHidden())
        body = request_body(draft)
        self.assertEqual(tuple(mod["id"] for mod in body["mods"]), ORDER)
        for name, values in SECTIONS.items():
            self.assertEqual(profiles.section_values(body["iniOverrides"], name), values, name)
        self.assertEqual(body["gameIniOverrides"].count("HarvestResourceItemAmountClassMultipliers="), 10)


if __name__ == "__main__":
    unittest.main()
