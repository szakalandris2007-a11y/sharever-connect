"""A profile, a list, a Mod Doctor fix or a followed list never empties a world's mods by accident (24 Dec).

A sharever.world settings file with a mod's own section ([Eternal]) was read as a world profile with no mods, and
"Use in a world" sent that empty list: one click took every mod out of the world. Now the file keeps its kind, a
profile without mods never touches a world's mods, an empty list never goes out, and mods only leave a world after a
question whose recommended answer keeps them. Against the local fake of sharever.app; nothing reaches the network."""

import json
import unittest
from types import SimpleNamespace
from unittest import mock

from sharever_connect import ark_profiles, pack_keeper
from sharever_connect.mods_api import ModEntry, ModList, Settings
from sharever_connect.views import builder_changes, mods_browse, mods_dialogs, mods_doctor, mods_import, mods_kinds
from sharever_connect.views import mods_page, mods_parts
from tests.test_mods_follow import GAME_INI, INI, FollowAtStart, ProfileSite
from tests.test_mods_page import ETERNAL, PRIMAL, S_PLUS, WORLD, Base

ETERNAL_INI = "[Eternal]\nEternalMaxLevel=600\n"
SWAPS = "[/script/shootergame.shootergamemode]\n" + "".join(
    f'NPCReplacements=(FromClassName="A{n}_C",ToClassName="")\n' for n in range(186))


FILTER = "[/script/shootergame.shootergamemode]\n" + "".join(
    f'NPCReplacements=(FromClassName="Ant{n}_Character_BP_AE_C",ToClassName="")\n' for n in range(131))


def world_file(kind=None, version=3, mods=(), ini="", game=""):
    doc = {"format": "sharever.world", "version": version, "game": "ark_se", "name": "File", "mapId": "TheIsland",
           "settings": {}, "iniOverrides": ini, "gameIniOverrides": game, "mods": [mod.to_json() for mod in mods]}
    if kind:
        doc["kind"] = kind
    return json.dumps(doc)


class TheFileKeepsItsKind(unittest.TestCase):
    def test_every_kind_and_version_with_and_without_ini_texts(self):
        for version in (1, 2, 3):
            for kind in ("mods", "settings", "world") if version == 3 else (None,):
                for ini in ("", INI, ETERNAL_INI):
                    for game in ("", GAME_INI, SWAPS):
                        with self.subTest(version=version, kind=kind, ini=ini[:9], game=len(game)):
                            found = ark_profiles.read("a.sharever.world",
                                                      world_file(kind, version, (S_PLUS,), ini, game).encode())
                            self.assertEqual(found.kind, kind or "world")
                            self.assertEqual([mod[0] for mod in found.mods], [S_PLUS.id])

    def test_an_ini_import_is_still_a_world_profile(self):
        self.assertEqual(ark_profiles.read("Game.ini", GAME_INI.encode()).kind, "world")

    def test_saving_a_settings_file_keeps_it_a_settings_profile(self):
        profile = ark_profiles.read("a.sharever.world", world_file("settings", ini=ETERNAL_INI).encode())
        kind, entries, settings = mods_kinds.share_parts(profile)
        self.assertEqual((kind, entries, "EternalMaxLevel=600" in settings.ini), ("settings", (), True))


class InAWorld(Base):
    """Use in a world, from the file to what is sent."""

    def setUp(self):
        super().setUp()
        self.site = ProfileSite()
        self.site.world["mods"] = [S_PLUS.to_json(), PRIMAL.to_json()]
        self.view.model._world_call = self.site.call
        self.press = None     # which button of the question is pressed: "keep", "remove" or None (closed)

    def fake_exec(self, dialog):
        found = super().fake_exec(dialog)
        if isinstance(dialog, builder_changes.RemoveFromWorld):
            {"keep": dialog.confirm_button.click, "remove": dialog.cancel_button.click,
             None: dialog.reject}[self.press]()
        return found

    def sent(self):
        return [body for path, body in self.site.calls if path == "worlds/update"]

    def ids(self):
        return [mod["id"] for mod in self.site.world["mods"]]

    def use(self, kind, mods=(), settings=None):
        made = self.api.save(name="Pack", kind=kind, mods=list(mods), settings=settings)
        self.view.use_in_world(self.api.get(made.id))
        return self.last(mods_dialogs.UseInWorld if kind == "mods" else mods_kinds.UseProfileInWorld)

    @staticmethod
    def lines(dialog):
        return [line.text.text() for line in dialog.findChildren(mods_parts.NoteLine) if line.text.text()]

    def test_no_file_without_mods_ever_empties_a_world(self):
        for version in (1, 2, 3):
            for kind in ("settings", "world") if version == 3 else (None,):
                for ini, game in ((ETERNAL_INI, ""), ("", SWAPS), (INI, GAME_INI)):
                    if version == 1 and not ini:
                        continue   # version 1 has no Game.ini text
                    with self.subTest(version=version, kind=kind, ini=ini[:9]):
                        profile = ark_profiles.read("a.sharever.world",
                                                    world_file(kind, version, (), ini, game).encode())
                        shared, entries, settings = mods_kinds.share_parts(profile)
                        self.site.calls.clear()
                        self.site.world.update(settings={}, iniOverrides="", gameIniOverrides="")
                        dialog = self.use(shared, entries, settings)
                        self.assertIn(mods_kinds.MODS_STAY, self.lines(dialog))
                        dialog.confirm_button.click()
                        body, = self.sent()
                        self.assertNotIn("mods", body)
                        self.assertEqual(self.ids(), [S_PLUS.id, PRIMAL.id])
                        self.assertEqual(self.server.worlds[WORLD], {}, "its link to a list stays as it was")
        self.assertFalse([d for d in self.dialogs if isinstance(d, builder_changes.RemoveFromWorld)])

    def test_a_file_the_profile_has_no_lines_for_stays_as_the_world_has_it(self):
        dialog = self.use("settings", settings=Settings(ini="", game_ini=SWAPS))
        self.assertIn("The world’s other settings stay.", self.lines(dialog))
        dialog.confirm_button.click()
        body, = self.sent()
        self.assertNotIn("iniOverrides", body)
        self.assertEqual(self.site.world["iniOverrides"], "[ServerSettings]\nXPMultiplier=1.0\n")

    def spawn_filter(self, on):
        """A sharever.world file with the world's own mods, mod sections and (``on``) 131 lines that take animals out."""
        text = world_file("world", 3, (S_PLUS, PRIMAL), ETERNAL_INI, FILTER if on else "")
        kind, entries, settings = mods_kinds.share_parts(ark_profiles.read("Filter.sharever.world", text.encode()))
        self.assertEqual((kind, [mod.id for mod in entries]), ("world", [S_PLUS.id, PRIMAL.id]))
        return self.use(kind, entries, settings)

    def test_a_spawn_filter_goes_in_whole_and_can_be_taken_out_again(self):
        dialog = self.spawn_filter(True)
        shown = self.lines(dialog)
        self.assertIn("Added: NPCReplacements: 131 lines", shown)
        self.assertFalse([line for line in shown if builder_changes.CAN_GO in line])
        dialog.confirm_button.click()
        body = self.sent()[-1]
        self.assertEqual([line for line in body["gameIniOverrides"].splitlines() if line.startswith("NPC")],
                         [line for line in FILTER.splitlines() if line.startswith("NPC")], "all, in order, as written")
        self.assertEqual(self.ids(), [S_PLUS.id, PRIMAL.id])
        # Off again: the second file has no Game.ini lines. They stay until the player says they go.
        dialog = self.spawn_filter(False)
        self.assertIn("The world’s other settings stay.", self.lines(dialog))
        row = dialog.off_rows["gameIniOverrides"]
        self.assertEqual((row.title.text(), row.isChecked()), ("Remove the world’s 131 lines from Game.ini", False))
        dialog.confirm_button.click()
        self.assertNotIn("gameIniOverrides", self.sent()[-1])
        self.assertIn("NPCReplacements", self.site.world["gameIniOverrides"])
        dialog = self.spawn_filter(False)
        dialog.off_rows["gameIniOverrides"].click()
        self.assertIn("Game.ini: 131 lines would go.", self.lines(dialog))
        self.assertIn("Removed: NPCReplacements: 131 lines", self.lines(dialog))
        dialog.confirm_button.click()
        self.assertEqual(self.sent()[-1]["gameIniOverrides"], "")
        self.assertEqual(self.site.world["gameIniOverrides"], "")
        self.assertEqual(self.ids(), [S_PLUS.id, PRIMAL.id])

    def test_a_profile_with_nothing_in_it_sends_nothing(self):
        dialog = self.use("world", settings=Settings(ini="", game_ini=""))
        self.assertIn("This profile has nothing to change here.", self.lines(dialog))
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.accept()
        self.assertEqual(self.sent(), [])

    def test_a_profile_that_would_take_mods_out_names_them_and_keeping_is_the_loud_button(self):
        self.press = "keep"
        dialog = self.use("world", (ETERNAL,), Settings(ini=INI))
        self.assertIn(f"2 mods would go: {S_PLUS.label}, {PRIMAL.label}. {builder_changes.CAN_GO}", self.lines(dialog))
        dialog.confirm_button.click()
        question = self.last(builder_changes.RemoveFromWorld)
        self.assertEqual((question.heading.text(), question.confirm_button.text(), question.cancel_button.text()),
                         ("Remove 2 mods from Primal Sunday?", "Keep my mods", "Remove 2 mods"))
        self.assertTrue(question.confirm_button.isDefault())
        self.assertIn(builder_changes.CAN_GO, question.detail.text())
        self.assertIn(builder_changes.BACKUP, self.texts(question))
        body, = self.sent()
        self.assertEqual((sorted(body["settings"]), "mods" in body), (["HarvestAmountMultiplier", "XPMultiplier"], False))
        self.assertEqual(self.server.worlds[WORLD], {}, "not linked: the next start would ask to take them out")
        self.assertIn("keeps its mods", self.toasts[-1][1])

    def test_keeping_the_mods_of_a_profile_without_settings_says_nothing_changed(self):
        self.press = "keep"
        dialog = self.use("world", (ETERNAL,), Settings(ini="", game_ini=""))
        dialog.confirm_button.click()
        self.assertNotIn(mods_kinds.KEEP_NOTE, self.texts(self.last(builder_changes.RemoveFromWorld)))
        self.assertEqual((self.sent(), dialog.status.text.text()), ([], mods_page.KEPT_AND_NOTHING))

    def test_a_late_second_read_never_takes_a_choice_back(self):
        self.site.world["gameIniOverrides"] = FILTER
        reads, read = [], self.view.model.read_world
        self.view.model.read_world = lambda world, then, on_error: reads.append(then) or read(world, then, on_error)
        dialog = self.spawn_filter(False)
        reply = dialog.reply
        dialog.read_preview()
        dialog.off_rows["gameIniOverrides"].click()
        reads[0](reply)   # the first read answers once more, late
        self.assertTrue(dialog.off_rows["gameIniOverrides"].isChecked())

    def test_remove_does_it_and_closing_the_question_changes_nothing(self):
        dialog = self.use("world", (ETERNAL,), Settings(ini=INI))
        dialog.confirm_button.click()
        self.assertEqual(self.sent(), [], "closed: nothing changes")
        self.assertTrue(dialog.confirm_button.isEnabled(), "it can still be used")
        self.press = "remove"
        dialog.confirm_button.click()
        self.assertEqual(self.ids(), [ETERNAL.id])
        self.assertEqual(self.toasts[-1][0], "Profile set")

    def test_a_mod_list_asks_the_same_and_keep_leaves_the_world_alone(self):
        for press, after in ((None, [S_PLUS.id, PRIMAL.id]), ("keep", [S_PLUS.id, PRIMAL.id]), ("remove", [PRIMAL.id])):
            with self.subTest(press=press):
                self.press = press
                self.use("mods", (PRIMAL,)).confirm_button.click()
                self.assertEqual(self.last(builder_changes.RemoveFromWorld).cancel_button.text(), "Remove 1 mod")
                self.assertEqual(self.ids(), after)

    def test_nothing_goes_no_question(self):
        self.use("mods", (PRIMAL, S_PLUS, ETERNAL)).confirm_button.click()
        self.assertEqual(self.ids(), [PRIMAL.id, S_PLUS.id, ETERNAL.id])
        self.assertFalse([d for d in self.dialogs if isinstance(d, builder_changes.RemoveFromWorld)])

    def test_an_empty_list_or_a_world_read_without_its_mods_is_never_written(self):
        empty = ModList.read({**self.server.full(self.server.lists[self.api.save(name="A", mods=[PRIMAL]).id]),
                              "mods": []})
        failed = []
        self.view.model.use_in_world(WORLD, empty, "follow", None, failed.append)
        del self.site.world["mods"]
        full = self.api.get(self.api.save(name="B", mods=[PRIMAL]).id)
        self.view.model.use_in_world(WORLD, full, "follow", None, failed.append, ask=lambda goes: True)
        said = []
        mods_browse.add_to_world(self.view.model, WORLD, SimpleNamespace(id=PRIMAL.id, title="P"),
                                 lambda *words: said.append(words))
        dialog = self.use("world", (ETERNAL,), Settings(ini=INI))
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual((self.sent(), failed[0], len(failed), len(said)), ([], mods_page.NO_MODS_TO_USE, 2, 1))

    def test_repeated_keys_count_line_by_line(self):
        dialog = self.use("settings", settings=Settings(ini="", game_ini=SWAPS))
        lines = self.lines(dialog)
        self.assertIn("Game.ini: 186 changes. The profile’s lines replace the world’s own.", lines)
        self.assertIn("Added: NPCReplacements: 186 lines", lines)


class CountedLines(unittest.TestCase):
    def words(self, old, new):
        found = mods_parts.ini_changes(old, new)
        return [mods_parts.change_words(*change) for change in found], mods_parts.change_count(found)

    def test_one_or_many_lines_of_a_key(self):
        self.assertEqual(self.words("A=1\nB=2\n", "A=3\nC=4\n"),
                         ([("A: 1 → 3", "Changed"), ("C = 4", "Added"), ("B = 2", "Removed")], 3))
        self.assertEqual(self.words("N=1\nN=2\nN=3\n", "N=1\nN=2\nN=3\n"), ([], 0))
        self.assertEqual(self.words("N=1\nN=2\n", "N=1\nN=2\nN=3\n"), ([("N = 3", "Added")], 1))
        self.assertEqual(self.words("N=1\nN=2\nN=3\n", "N=3\n"), ([("N: 2 lines", "Removed")], 2))
        self.assertEqual(self.words("N=1\nN=2\n", "N=5\nN=6\nN=7\n"), ([("N: 2 lines out, 3 lines in", "Changed")], 3))
        self.assertEqual(self.words("N=1\nN=2\n", "N=2\nN=1\n"), ([("N: 2 → 1", "Changed")], 1))


class OtherWays(unittest.TestCase):
    def test_leaves_none(self):
        self.assertTrue(pack_keeper.leaves_none([1], ()))
        self.assertFalse(pack_keeper.leaves_none([], ()))
        self.assertFalse(pack_keeper.leaves_none([1], (2,)))

    def test_a_doctor_fix_never_empties_a_worlds_tab_or_a_list(self):
        picker = SimpleNamespace(set_mods=mock.Mock())
        world = mock.Mock(mods=(S_PLUS, PRIMAL), tab=SimpleNamespace(picker=picker))
        shared = mock.Mock(mods=(S_PLUS, PRIMAL), api=mock.Mock())
        for kind, subject in ((mods_doctor.WorldTabSubject, world), (mods_doctor.ListSubject, shared)):
            said = []
            kind.apply(subject, None, (), lambda *words: said.append(words))
            self.assertEqual(said, [(mods_doctor.NONE_LEFT, "")])
        picker.set_mods.assert_not_called()
        shared.api.save.assert_not_called()

    def test_sharing_a_worlds_setup_carries_its_mods(self):
        from sharever_connect.views.world_share import world_profile
        reply = {"mapId": "TheIsland", "settings": {}, "iniOverrides": ETERNAL_INI, "gameIniOverrides": SWAPS,
                 "mods": [S_PLUS.to_json()]}
        for kind, count in (("mods", 1), ("settings", 0), ("world", 1)):
            shared, entries, _settings = mods_kinds.share_parts(world_profile(reply, kind, "W"))
            self.assertEqual((shared, len(entries)), (kind, count))

    def test_an_import_into_a_profile_without_mods_keeps_the_ones_it_has(self):
        mine = ark_profiles.Profile(kind="world", mods=((S_PLUS.id, "S+", True),))
        file = ark_profiles.read("a.sharever.world", world_file("settings", ini=ETERNAL_INI).encode())
        self.assertEqual(ark_profiles.apply(mine, file, {"mods", "other", "section:Eternal"}).mods, mine.mods)


class TheImportSheet(Base):
    def test_a_settings_file_is_saved_as_a_settings_profile(self):
        for kind, button_words in (("settings", mods_import.SAVE_SETTINGS), ("world", mods_import.SAVE_PROFILE)):
            profile = ark_profiles.read("a.sharever.world", world_file(kind, ini=ETERNAL_INI).encode())
            opened = []
            sheet = mods_import.ImportPreview(None, profile, self.view.model, self.view.toast, opened=opened.append)
            self.assertEqual(sheet.save_profile.text().strip(), button_words)
            sheet.save_profile.click()
            self.assertEqual(opened[0].kind, kind)


class AWorldRead(unittest.TestCase):
    """worlds/get: a mod Connect can't read never looks like a mod the world doesn't have."""

    def read(self, mods):
        import io
        from sharever_connect.social import SocialClient
        doc = {"worldId": WORLD, "name": "W", "revision": 3, "canEdit": True, "mods": mods}

        class Reply(io.BytesIO):
            status = 200
        client = SocialClient("https://x.test", lambda: "t", opener=lambda request, timeout=None: Reply(
            json.dumps(doc).encode()))
        return client.parity("worlds/get", {"worldId": WORLD})

    def test_a_new_field_or_a_long_name_keeps_the_mod(self):
        found = self.read([{**S_PLUS.to_json(), "addedLater": 1}, {**PRIMAL.to_json(), "label": "x" * 200}])
        self.assertEqual([(mod["id"], sorted(mod)) for mod in found["mods"]],
                         [(S_PLUS.id, ["enabled", "id", "label"]), (PRIMAL.id, ["enabled", "id", "label"])])

    def test_one_that_cant_be_read_means_the_mods_arent_known(self):
        for odd in ({"id": "not one", "label": "", "enabled": True}, "x", {"id": S_PLUS.id + "\n", "enabled": True}):
            with self.subTest(odd=odd):
                self.assertNotIn("mods", self.read([S_PLUS.to_json(), odd]))
        self.assertEqual(self.read([])["mods"], [])


class TooBig(unittest.TestCase):
    def test_two_long_ini_texts_go_all_the_way(self):
        from sharever_connect import parity, social
        from sharever_connect.ark_studio_config import render
        swaps = "".join(f'NPCReplacements=(FromClassName="Mega_{n}_C",ToClassName="")\n' for n in range(3400))
        game = ("[/script/shootergame.shootergamemode]\n" + swaps)[:200_000].rpartition("\n")[0] + "\n"
        gus = "[Eternal]\n" + "".join(f"Option{n}=Value\n" for n in range(4500))
        body = {"worldId": WORLD, "expectedRevision": 1, "iniOverrides": gus, "gameIniOverrides": game}
        self.assertIsNone(social.request_problem(social._REQUESTS["worlds/update"], body))
        mods = [{"id": str(10_000_000 + n), "label": "x" * 80, "enabled": True} for n in range(200)]
        self.assertLess(len(json.dumps({**body, "mods": mods})), social.MAX_REPLY)
        written = render(gus, game, {}, (S_PLUS.id,))
        self.assertEqual((written[0].count("Option"), written[1].count("NPCReplacements")),
                         (4500, game.count("NPCReplacements")))
        found = ark_profiles.read("Game.ini", game.encode())
        self.assertEqual((len(found.other), found.left_out), (game.count("NPCReplacements"), ()))
        self.assertTrue(parity.INI_OVERRIDE_MAX >= len(game))

    def test_a_request_the_site_finds_too_long_says_so(self):
        import io
        import urllib.error
        from sharever_connect.social import MESSAGES, SocialClient, SocialError

        def refuse(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 413, "", {}, io.BytesIO(b'{"error":"invalid_request"}'))
        client = SocialClient("https://x.test", lambda: "t", opener=refuse)
        with self.assertRaises(SocialError) as caught:
            client.parity("worlds/update", {"worldId": WORLD, "expectedRevision": 1, "iniOverrides": INI})
        self.assertEqual((caught.exception.code, caught.exception.status), ("too_big", 413))
        self.assertIn("nothing changed", MESSAGES["too_big"])


class AFollowedList(FollowAtStart):
    def test_a_new_version_without_mods_leaves_the_worlds_own(self):
        self.link()
        self.newer()
        item = self.server.lists[self.list_id]
        item["kind"], item["mods"], item["settings"] = "world", [], {"ini": INI}
        _took, done = self.run_step()
        self.assertEqual(done, [1], "the world starts")
        self.assertEqual([path for path, _ in self.social.calls], ["worlds/get"])


del FollowAtStart, Base   # their own tests run in their modules
if __name__ == "__main__":
    unittest.main()
