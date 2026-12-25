"""One file in one step (0.5.5): "Use in a world" puts a profile's ordinary settings in as typed settings.

25 Dec: a world had Harvest amount 8 on its Settings tab, the profile's 15 went in only as an INI line, the typed 8
won in ARK's files, and the window still said "Settings set"."""

import json
import unittest
from types import SimpleNamespace
from unittest import mock

from sharever_connect import mods_api, profile_in_world
from sharever_connect.ark_studio_config import Ini, render
from sharever_connect.mods_api import Settings
from sharever_connect.views import mods_kinds, mods_page, mods_parts, wild_respawn
from sharever_connect.views.world_settings import WorldSettingsTab
from tests.test_mods_follow import ProfileSite
from tests.test_mods_page import S_PLUS, WORLD, Base

MODE = "/script/shootergame.shootergamemode"
INI = ("[ServerSettings]\nHarvestAmountMultiplier=15.000000\nXPMultiplier=20.0\nTamingSpeedMultiplier=30.0\n\n"
       "[PrimalFear]\nPreventKamikazeDodoSpawn=true\n")
GAME_INI = (f"[{MODE}]\nMatingIntervalMultiplier=0.01\nPerLevelStatsMultiplier_DinoTamed[0]=0.4\n"
            'NPCReplacements=(FromClassName="A_C",ToClassName="")\nNPCReplacements=(FromClassName="B_C",ToClassName="")\n')
TYPED = {"HarvestAmountMultiplier": 8.0, "XPMultiplier": 7.5, "TamingSpeedMultiplier": 10.0, "HarvestXPMultiplier": 1.5}


def written(world):
    """What the host writes into ARK's files for ``world``: {key: [values]}, both files together."""
    found = {}
    for text in render(world["iniOverrides"], world["gameIniOverrides"], world["settings"], []):
        for line in Ini(text).lines:
            if line.key:
                found.setdefault(line.key, []).append(line.value.strip())
    return found


class Site(ProfileSite):
    """A world with typed settings and no INI lines."""

    def __init__(self):
        super().__init__()
        self.refusal = None
        self.world.update(settings=dict(TYPED), iniOverrides="", gameIniOverrides="")

    def call(self, path, body, callback, words=""):
        if self.refusal and path == "worlds/update":
            callback(None, self.refusal, "forbidden")
            return True
        return super().call(path, body, callback, words)


class OneStep(Base):
    def setUp(self):
        super().setUp()
        self.site = Site()
        self.view.model._world_call = self.site.call

    def open(self, ini=INI, game=GAME_INI, kind="settings", mods=None):
        made = self.api.save(name="Rates", kind=kind, settings=Settings(ini=ini, game_ini=game),
                             **({"mods": mods} if mods else {}))
        self.view.use_in_world(self.api.get(made.id))
        return self.last(mods_kinds.UseProfileInWorld)

    def lines(self, dialog):
        return [line.text.text() for line in dialog.what.findChildren(mods_parts.NoteLine) + [dialog.stay_line]
                if line.text.text()]

    def sent(self):
        return [body for path, body in self.site.calls if path == "worlds/update"]

    def test_the_real_case_typed_8_and_the_file_says_15(self):
        dialog = self.open()
        shown = "\n".join(self.lines(dialog))
        for words in ("Harvest amount: 8 → 15", "Experience: 7.5 → 20", "Taming speed: 10 → 30"):
            self.assertIn(words, shown)
        dialog.confirm_button.click()
        body, = self.sent()
        self.assertEqual({key: body["settings"][key] for key in list(TYPED)[:3]},
                         {"HarvestAmountMultiplier": 15.0, "XPMultiplier": 20.0, "TamingSpeedMultiplier": 30.0})
        files = written(self.site.world)
        self.assertEqual([files[key] for key in list(TYPED)[:3]], [["15"], ["20"], ["30"]], "each once, the file's")
        self.assertEqual(files["HarvestXPMultiplier"], ["1.5"], "what the file doesn't name stays as it is")
        self.assertEqual(files["MatingIntervalMultiplier"], ["0.01"])
        self.assertEqual(self.toasts[-1][0], "Settings set")
        self.assertIn("They apply at the next start.", self.toasts[-1][1])

    def test_no_setting_goes_as_a_line_too_and_the_other_lines_stay_as_they_are(self):
        self.open().confirm_button.click()
        body, = self.sent()
        self.assertEqual(body["iniOverrides"].strip(), "[PrimalFear]\nPreventKamikazeDodoSpawn=true")
        self.assertEqual([line for line in body["gameIniOverrides"].splitlines() if line],
                         [f"[{MODE}]", 'NPCReplacements=(FromClassName="A_C",ToClassName="")',
                          'NPCReplacements=(FromClassName="B_C",ToClassName="")'])
        self.assertEqual(set(body), {"worldId", "expectedRevision", "settings", "iniOverrides", "gameIniOverrides"})
        self.assertEqual(body["settings"]["PerLevelStatsMultiplier_DinoTamed[0]"], 0.4)

    def test_a_world_with_both_gets_the_typed_value_and_loses_the_old_line(self):
        self.site.world["iniOverrides"] = "[ServerSettings]\nHarvestAmountMultiplier=15.0\n[OtherMod]\nKeep=1\n"
        dialog = self.open(ini="[ServerSettings]\nHarvestAmountMultiplier=15\n", game="")
        self.assertIn("Harvest amount: 8 → 15", "\n".join(self.lines(dialog)), "8 is what the game has now, not the line")
        dialog.confirm_button.click()
        body, = self.sent()
        self.assertEqual(body["settings"], {"HarvestAmountMultiplier": 15.0})
        self.assertNotIn("HarvestAmountMultiplier", self.site.world["iniOverrides"])
        self.assertIn("[OtherMod]\nKeep=1", self.site.world["iniOverrides"], "the world's other lines stay")
        self.assertNotIn("gameIniOverrides", body)

    def test_a_line_the_world_has_for_a_setting_the_file_doesnt_name_stays(self):
        self.site.world["gameIniOverrides"] = f"[{MODE}]\nbAllowFlyerSpeedLeveling=True\nMatingIntervalMultiplier=5\n"
        self.site.world["settings"].pop("MatingIntervalMultiplier", None)
        dialog = self.open()
        self.assertIn("Time between matings: 5 → 0.01", "\n".join(self.lines(dialog)))
        self.assertFalse([line for line in self.lines(dialog) if "FlyerSpeed" in line], "nothing said of it: it stays")
        dialog.confirm_button.click()
        files = written(self.site.world)
        self.assertEqual((files["bAllowFlyerSpeedLeveling"], files["MatingIntervalMultiplier"]), (["True"], ["0.01"]))

    def test_a_value_the_settings_tab_would_refuse_is_never_claimed(self):
        dialog = self.open(ini="[ServerSettings]\nHarvestAmountMultiplier=lots\nXPMultiplier=20\n", game="")
        shown = "\n".join(self.lines(dialog))
        self.assertIn("Harvest amount stays at 8", shown)
        self.assertNotIn("lots", shown)
        dialog.confirm_button.click()
        self.assertEqual(self.sent()[0]["settings"], {"XPMultiplier": 20.0})
        self.assertEqual(written(self.site.world)["HarvestAmountMultiplier"], ["8"])

    def test_nothing_to_change_says_so(self):
        dialog = self.open(ini="[ServerSettings]\nHarvestAmountMultiplier=8\n", game="")
        self.assertIn("Settings: no change. The world has these values already.", self.lines(dialog))

    def test_every_change_is_shown_also_when_there_are_many(self):
        keys = [f"PerLevelStatsMultiplier_{who}[{index}]" for who in ("Player", "DinoTamed", "DinoWild")
                for index in (0, 1, 7, 8)]
        dialog = self.open(ini="", game=f"[{MODE}]\n" + "".join(f"{key}=3.5\n" for key in keys))
        self.assertEqual("\n".join(self.lines(dialog)).count("→ 3.5"), len(keys))

    def test_a_world_changed_meanwhile_keeps_what_was_chosen_and_says_what_to_do(self):
        self.site.world["gameIniOverrides"] = f"[{MODE}]\nNPCReplacements=(FromClassName=\"A_C\",ToClassName=\"\")\n"
        dialog = self.open(ini="[ServerSettings]\nHarvestAmountMultiplier=15\n", game="")
        dialog.off_rows["gameIniOverrides"].click()
        self.site.stale = 1
        self.site.world["settings"]["HarvestAmountMultiplier"] = 9.0
        dialog.confirm_button.click()
        self.assertTrue(dialog.off_rows["gameIniOverrides"].isChecked(), "his choice is still there")
        self.assertIn("Harvest amount: 9 → 15", "\n".join(self.lines(dialog)))
        self.assertIn(mods_kinds.CHANGED_MEANWHILE, dialog.status.text.text())
        self.assertFalse(self.toasts, "nothing was set yet")
        dialog.confirm_button.click()
        self.assertEqual((self.site.world["settings"]["HarvestAmountMultiplier"], self.site.world["gameIniOverrides"]),
                         (15.0, ""))

    def test_the_answer_about_the_same_mods_isnt_asked_twice(self):
        dialog = self.open(kind="world", mods=[mods_api.ModEntry("123456789", "Another mod")])
        self.site.stale = 1
        with mock.patch.object(mods_kinds, "ask_world_removal", return_value="keep") as asked:
            dialog.confirm_button.click()
            dialog.confirm_button.click()
        self.assertEqual(asked.call_count, 1)
        self.assertEqual([mod["id"] for mod in self.site.world["mods"]], [S_PLUS.id])

    def test_settings_set_only_after_sharever_app_took_it(self):
        dialog = self.open()
        self.site.refusal = "Sharever refused that."
        dialog.confirm_button.click()
        self.assertFalse(self.toasts)
        self.assertIn("refused", dialog.status.text.text())
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_only_the_owner(self):
        self.site.world["role"] = "admin"
        dialog = self.open()
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.status.text.text(), mods_page.OWNER_ONLY)

    def test_a_big_file_fits_the_request(self):
        many = "".join(f'NPCReplacements=(FromClassName="Creature{n:05}_Character_BP_C",ToClassName="")\n'
                       for n in range(2400))
        dialog = self.open(game=f"[{MODE}]\n{many}MatingIntervalMultiplier=0.01\n")
        dialog.confirm_button.click()
        body, = self.sent()
        self.assertGreater(len(body["gameIniOverrides"]), 150_000)
        self.assertLess(len(json.dumps(body).encode()), 1024 * 1024)
        self.assertEqual(body["gameIniOverrides"].count("NPCReplacements="), 2400)

    def test_what_stays_with_the_new_lines_counts_to_the_limit(self):
        kept = f"[{MODE}]\nbAllowFlyerSpeedLeveling=True\n"
        self.site.world["gameIniOverrides"] = kept
        filler = "x" * (mods_api.WORLD_INI_MAX - 12)
        full = mock.Mock(kind="settings", settings=Settings(ini="", game_ini=f"[A]\nk={filler}"), id="x", revision=1, mods=())
        problems = []
        self.view.model.use_profile_in_world(WORLD, full, 4, None, problems.append, world=dict(self.site.world))
        self.assertEqual((problems, self.sent()), ([mods_page.TOO_LONG_FOR_WORLD], []))


class WildCreatures(OneStep):
    """A file that changes creature lines: the ones that live there now stay until they are respawned (25 Dec)."""

    def setUp(self):
        super().setUp()
        self.kept = []
        hosting = SimpleNamespace(choose_respawn=lambda world, once: self.kept.append((world.key, once)))
        self.summary = {"worldId": WORLD, "role": "owner", "hostIsThisDevice": True}
        worlds = SimpleNamespace(web=SimpleNamespace(by_id=lambda: {WORLD.lower(): self.summary}),
                                 web_world=lambda summary: SimpleNamespace(key="k"))
        self.ctx.hosting, self.ctx.window = hosting, SimpleNamespace(views=[None, worlds])
        patcher = mock.patch.object(wild_respawn, "read_later", lambda _owner, _key, work, then, failed: then(work()))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_tick_is_offered_ticked_and_asks_for_one_respawn(self):
        dialog = self.open()
        self.assertEqual((dialog.respawn_box.isHidden(), dialog.respawn_box.isChecked(), dialog.respawn_box.text()),
                         (False, True, "Respawn wild creatures at the next start"))
        self.assertIn(wild_respawn.STAY, self.lines(dialog))
        self.assertEqual(self.kept, [], "nothing before Use")
        dialog.confirm_button.click()
        self.assertEqual(self.kept, [("k", True)])
        self.assertTrue(self.toasts[-1][1].endswith("They apply at the next start. Wild creatures respawn then."))

    def long_file(self):
        creatures = "".join(f'NPCReplacements=(FromClassName="Creature{n}_Character_BP_C",ToClassName="")\n'
                            for n in range(200))
        return self.open(game=f"{GAME_INI}\n[{MODE}]\n{creatures}", kind="world", mods=[S_PLUS])

    def in_sight(self, dialog, room, *controls):
        """``controls`` stand under what scrolls, in this order, whole and without scrolling."""
        self.assertIsNotNone(dialog.scroller, "its changes scroll")
        self.assertGreater(dialog.scroller.verticalScrollBar().maximum(), 0)
        self.assertEqual(dialog.scroller.verticalScrollBar().value(), 0)
        self.assertLessEqual(dialog.height(), room)
        bottom = dialog.scroller.geometry().bottom()
        for control in controls:
            self.assertFalse(dialog.scroller.isAncestorOf(control))
            at = control.rect().translated(control.mapTo(dialog, control.rect().topLeft()))
            self.assertTrue(control.isVisible() and dialog.rect().contains(at), at)
            self.assertGreaterEqual(control.height(), control.minimumSizeHint().height())
            self.assertGreater(at.top(), bottom)
            bottom = at.bottom()

    ROOMS = (620, 540, 430)   # 90 % of a screen's height: 768 px at 150 % is 460, 1080 px at 200 % is 486

    def test_the_tick_and_the_button_are_in_sight_with_a_long_file(self):
        """A tick that is on by default is seen before the button is pressed, whatever scrolls above it."""
        dialog = self.long_file()
        for room in self.ROOMS:
            with self.subTest(room=room), mock.patch.object(dialog, "room", lambda _screen, room=room: room):
                dialog.show()
                dialog.fit()
                self.in_sight(dialog, room, dialog.stay_line, dialog.respawn_box, dialog.confirm_button)

    def test_why_it_was_refused_is_in_sight_with_a_long_file(self):
        for room in self.ROOMS:
            for changed in (False, True):
                with self.subTest(room=room, changed=changed):
                    dialog = self.long_file()
                    with mock.patch.object(dialog, "room", lambda _screen, room=room: room):
                        dialog.show()
                        self.site.refusal, self.site.stale = (None, 1) if changed else ("Sharever refused that.", 0)
                        dialog.confirm_button.click()
                        self.site.refusal = None
                        self.assertIn(mods_kinds.CHANGED_MEANWHILE if changed else "refused",
                                      dialog.status.text.text())
                        self.in_sight(dialog, room, dialog.stay_line, dialog.respawn_box, dialog.status,
                                      dialog.confirm_button)
                        text = dialog.status.text
                        self.assertGreaterEqual(text.height(), text.heightForWidth(text.width()), "every line of it")

    def test_what_changes_now_is_whole_after_the_world_changed_meanwhile(self):
        """The refusal says to look at it: the new list was measured before its lines showed, and got squeezed."""
        for room in (930, *self.ROOMS):
            with self.subTest(room=room):
                dialog = self.long_file()
                with mock.patch.object(dialog, "room", lambda _screen, room=room: room):
                    dialog.show()
                    dialog.fit()
                    self.site.stale = 1
                    dialog.confirm_button.click()
                    self.assertIn(mods_kinds.CHANGED_MEANWHILE, dialog.status.text.text())
                    self.assertGreater(dialog.lines.count(), 3)
                    for index in range(dialog.lines.count()):
                        text = dialog.lines.itemAt(index).widget().text
                        self.assertTrue(text.isVisible())
                        self.assertGreaterEqual(text.height(), text.heightForWidth(text.width()), text.text())

    def test_without_the_tick_it_says_they_stay(self):
        dialog = self.open()
        dialog.respawn_box.setChecked(False)
        self.site.stale = 1
        dialog.confirm_button.click()
        self.assertFalse(dialog.respawn_box.isChecked(), "his choice is kept when the world changed meanwhile")
        dialog.confirm_button.click()
        self.assertEqual(self.kept, [])
        self.assertTrue(self.toasts[-1][1].endswith(wild_respawn.STAY))

    def test_no_word_of_it_when_no_creature_line_changes(self):
        self.site.world["gameIniOverrides"] = GAME_INI
        for ini, game in ((INI, GAME_INI), (INI, "")):
            dialog = self.open(ini, game)
            self.assertTrue(dialog.respawn_box.isHidden())
            self.assertNotIn(wild_respawn.STAY, self.lines(dialog))
            dialog.confirm_button.click()
        self.assertEqual(self.kept, [])
        self.assertNotIn("Wild creatures", self.toasts[-1][1])

    def test_a_world_another_pc_hosts_gets_only_the_sentence(self):
        self.summary["hostIsThisDevice"] = False
        dialog = self.open()
        self.assertTrue(dialog.respawn_box.isHidden())
        self.assertIn(wild_respawn.STAY, self.lines(dialog))
        dialog.confirm_button.click()
        self.assertEqual(self.kept, [])
        self.assertTrue(self.toasts[-1][1].endswith(wild_respawn.STAY))

    def test_a_refused_save_asks_for_nothing(self):
        self.site.refusal = "Sharever refused that."
        self.open().confirm_button.click()
        self.assertEqual(self.kept, [])

    def test_the_link_failing_after_the_save_doesnt_lose_the_respawn(self):
        dialog = self.open(kind="world", mods=[S_PLUS])
        with mock.patch.object(self.view.model, "act", lambda _name, _work, _then, on_error: on_error(None)), \
                mock.patch.object(mods_page, "error_text", lambda _error: "No link."):
            dialog.confirm_button.click()
        self.assertEqual(self.kept, [("k", True)])


class Plan(unittest.TestCase):
    def test_a_setting_of_another_map_stays_a_line(self):
        from sharever_connect.ark_catalog import catalog
        item = next(item for item in catalog().form() if item.maps and "TheIsland" not in item.maps)
        text = f"[{item.section}]\n{item.key}={'True' if item.type == 'boolean' else 2}\n"
        found = profile_in_world.plan(text if item.file == "GameUserSettings.ini" else "",
                                      text if item.file == "Game.ini" else "", {"mapId": "TheIsland", "settings": {}})
        self.assertEqual(found.settings, {})
        self.assertIn(item.key, "".join(found.texts.values()))

    def test_a_setting_under_the_wrong_header_stays_a_line(self):
        found = profile_in_world.plan("[OtherMod]\nXPMultiplier=5\n", "", {"settings": {}})
        self.assertEqual((found.settings, found.texts["iniOverrides"]), ({}, "[OtherMod]\nXPMultiplier=5\n"))


class OpenSettingsTab(Base):
    """The world's open Settings tab shows what was set from the Mods page."""

    def tab(self):
        self.site = Site()
        tab = WorldSettingsTab(("web", {"worldId": WORLD, "mapId": "TheIsland"}), self.site.call, self.ctx.toast)
        self.addCleanup(tab.deleteLater)
        return tab

    def test_the_new_numbers_show_and_an_edit_of_his_stays(self):
        tab = self.tab()
        tab.take("XPMultiplier", 3.0)
        tab.world_updated({"worldId": WORLD.upper(), "expectedRevision": 4, "settings": {"HarvestAmountMultiplier": 15.0},
                           "gameIniOverrides": "[A]\nb=1\n"}, {"revision": 5})
        self.assertEqual((tab.base["HarvestAmountMultiplier"], tab.edits, tab.revision, tab.game_ini),
                         (15.0, {"XPMultiplier": 3.0}, 5, "[A]\nb=1\n"))
        tab.show()
        self.assertEqual(tab.base["HarvestAmountMultiplier"], 15.0)

    def test_another_worlds_change_and_its_own_save_change_nothing_here(self):
        tab = self.tab()
        tab.world_updated({"worldId": "other", "expectedRevision": 4, "settings": {"XPMultiplier": 1.0}}, {"revision": 5})
        tab.saving = True
        tab.world_updated({"worldId": WORLD, "expectedRevision": 4, "settings": {"XPMultiplier": 1.0}}, {"revision": 5})
        self.assertEqual((tab.base["XPMultiplier"], tab.revision), (7.5, 4))

    def test_after_a_change_it_never_read_the_revision_stays_so_a_save_reads_again(self):
        tab = self.tab()
        tab.world_updated({"worldId": WORLD, "expectedRevision": 9, "settings": {"XPMultiplier": 2.0}}, {"revision": 10})
        self.assertEqual((tab.base["XPMultiplier"], tab.revision), (2.0, 4))


if __name__ == "__main__":
    unittest.main()
