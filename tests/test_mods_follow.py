"""Mods 0.5.0 follow-up: settings and world profiles shared like mod lists, and Follow.

Against the local fake of sharever.app (tests/fake_mods_server.py), which keeps the server's exact rules for
modlists/save (every rule has its negative test here), worlds/modlist (mods and world lists only) and a deleted
list (its follows stay; get answers not_found). Nothing here reaches the network; dialogs never block."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from sharever_connect import ark_profiles, mods_api, mods_follow
from sharever_connect.mods_api import ModsApi, ModsError, Settings
from sharever_connect.views import mods_dialogs, mods_kinds, mods_list, mods_page, mods_parts, profiles_view
from sharever_connect.views import mods_follow as follow_view
from tests.fake_mods_server import FakeModsServer
from tests.test_mods_page import APP, ETERNAL, PRIMAL, S_PLUS, WORLD, Base, now

INI = "[ServerSettings]\nXPMultiplier=2.0\nHarvestAmountMultiplier=3.0\n"
GAME_INI = "[/script/shootergame.shootergamemode]\nBabyMatureSpeedMultiplier=10.0\n"
del APP   # the QApplication is made by test_mods_page


def save_raw(server, **body):
    """modlists/save straight to the fake (no client check): the server's own answer."""
    doc = {"name": "Profile", "gameId": "ark_se", **body}
    return server.post("modlists/save", doc)


class ServerRules(unittest.TestCase):
    """The fake mirrors sharever.app's modlists/save rules exactly; each one refused with its field."""

    def setUp(self):
        self.server = FakeModsServer()

    def refused(self, field, status=400, code="invalid_request", **body):
        with self.assertRaises(ModsError) as caught:
            save_raw(self.server, **body)
        self.assertEqual((caught.exception.status, caught.exception.code, caught.exception.field),
                         (status, code, field), body.get("kind"))

    def test_kind_must_be_one_of_three(self):
        self.refused("kind", kind="pack", mods=[S_PLUS.to_json()])

    def test_a_mod_list_needs_a_mod_and_no_settings(self):
        self.refused("mods", kind="mods", mods=[])
        self.refused("settings", kind="mods", mods=[S_PLUS.to_json()], settings={"ini": INI})

    def test_profiles_need_settings_and_may_have_no_mods(self):
        self.refused("settings", kind="settings", mods=[])
        self.refused("settings", kind="world", mods=[S_PLUS.to_json()])
        self.refused("settings", kind="settings", mods=[], settings=None)
        made = save_raw(self.server, kind="settings", mods=[], settings={"ini": INI})["list"]
        self.assertEqual((made["kind"], made["mods"], made["settings"]), ("settings", [], {"ini": INI}))
        world = save_raw(self.server, kind="world", mods=[S_PLUS.to_json()],
                         settings={"ini": INI, "gameIni": GAME_INI, "mapId": "Ragnarok"})["list"]
        self.assertEqual([entry["id"] for entry in world["mods"]], [S_PLUS.id], "a world profile carries its mods")

    def test_settings_hold_only_ini_game_ini_and_map(self):
        self.refused("settings", kind="settings", mods=[], settings={"ini": INI, "mods": "x"})
        self.refused("settings", kind="settings", mods=[], settings={"launch": ""})

    def test_each_ini_text_is_at_most_204800_bytes(self):
        fits = "a" * mods_api.INI_MAX
        save_raw(self.server, kind="settings", mods=[], settings={"ini": fits})
        wide = "a" * 204_000 + "é" * 500    # fewer characters than the limit, more bytes
        self.refused("settings.ini", kind="settings", mods=[], settings={"ini": wide})
        self.refused("settings.gameIni", kind="settings", mods=[], settings={"gameIni": "a" * (mods_api.INI_MAX + 1)})

    def test_forbidden_keys_are_refused_in_either_file(self):
        for key in mods_api.FORBIDDEN_KEYS:
            for name in ("ini", "gameIni"):
                with self.subTest(key=key, file=name):
                    self.refused(f"settings.{name}", kind="settings", mods=[],
                                 settings={name: f"[ServerSettings]\n{key}=secret\n"})
        self.refused("settings.ini", kind="settings", mods=[], settings={"ini": "rconport=27020"})

    def test_remote_urls_are_refused(self):
        self.refused("settings.ini", kind="settings", mods=[], settings={"ini": "[S]\nBanListURL=x\n"})
        self.refused("settings.ini", kind="settings", mods=[], settings={"ini": "[S]\nMessage=https://x.example\n"})
        self.refused("settings.gameIni", kind="settings", mods=[], settings={"gameIni": "[S]\nA=http://x\n"})
        save_raw(self.server, kind="settings", mods=[], settings={"ini": "[S]\nMessage=see https://later\n"})

    def test_map_id_pattern(self):
        for bad in ("The Island", "Ragnarok!", "x" * 65, ""):
            with self.subTest(map_id=bad):
                self.refused("settings.mapId", kind="world", mods=[], settings={"mapId": bad})
        save_raw(self.server, kind="world", mods=[], settings={"mapId": "Valguero_P"})

    def test_the_whole_body_is_at_most_450_kb(self):
        self.refused(None, 413, "payload_too_large", kind="settings", mods=[],
                     settings={"ini": "a" * 200_000, "gameIni": "b" * 200_000, "mapId": "TheIsland"},
                     description="c" * 60_000)

    def test_at_most_200_mods(self):
        mods = [{"id": str(100000 + n), "label": "", "enabled": True} for n in range(201)]
        self.refused("mods", kind="world", mods=mods, settings={"ini": ""})

    def test_kind_and_game_cant_change_on_update(self):
        made = save_raw(self.server, kind="settings", mods=[], settings={"ini": INI})["list"]
        self.refused("kind", id=made["id"], expectedRevision=1, kind="world", mods=[], settings={"ini": INI})
        self.refused("gameId", id=made["id"], expectedRevision=1, kind="settings", mods=[], settings={"ini": INI},
                     gameId="ark_sa")

    def test_get_revision_and_list_carry_kind_and_settings(self):
        api = ModsApi(self.server.post)
        made = api.save(name="Boosted", kind="settings", settings=Settings(ini=INI))
        api.save(name="Boosted", kind="settings", settings=Settings(ini=INI + "TamingSpeedMultiplier=5\n"),
                 list_id=made.id, expected_revision=1)
        self.assertEqual(api.get(made.id).settings.ini, INI + "TamingSpeedMultiplier=5\n")
        self.assertEqual((api.revision(made.id, 1).kind, api.revision(made.id, 1).settings.ini), ("settings", INI))
        api.save(name="Pack", mods=[S_PLUS])
        self.assertEqual([item.kind for item in api.lists("mine", kind="settings").lists], ["settings"])
        self.assertEqual(len(api.lists("mine").lists), 2)

    def test_share_follow_and_publish_work_for_every_kind(self):
        api = ModsApi(self.server.post)
        for kind, settings in (("settings", Settings(ini=INI)), ("world", Settings(ini=INI, map_id="TheIsland"))):
            made = api.save(name=kind, kind=kind, mods=[S_PLUS] if kind == "world" else (), settings=settings)
            code, visibility = api.share(made.id)
            self.assertEqual(visibility, "link")
            self.server.lists[made.id]["owner"] = "friend"
            self.assertEqual(api.follow(share_code=code), made.id)
            self.server.lists[made.id]["owner"] = "me"
            self.assertEqual(api.publish(made.id).visibility, "public")

    def test_a_world_links_only_to_a_mod_list_or_a_world_profile(self):
        api = ModsApi(self.server.post)
        settings = api.save(name="Rates", kind="settings", settings=Settings(ini=INI))
        with self.assertRaises(ModsError) as caught:
            api.link_world(WORLD, settings.id, revision=1, sync="follow")
        self.assertEqual((caught.exception.code, caught.exception.field), ("invalid_request", "modlistId"))
        world = api.save(name="Whole", kind="world", mods=[S_PLUS], settings=Settings(ini=INI))
        self.assertEqual(api.link_world(WORLD, world.id, revision=1, sync="follow").modlist_id, world.id)

    def test_a_deleted_list_keeps_its_follows_and_answers_not_found(self):
        api = ModsApi(self.server.post)
        made = api.save(name="Theirs", mods=[S_PLUS])
        code, _ = api.share(made.id)
        self.server.lists[made.id]["owner"] = "friend"
        api.follow(share_code=code)
        self.server.user = "friend"
        ModsApi(self.server.post).delete(made.id)
        self.server.user = "me"
        self.assertIn(("me", made.id), self.server.follows, "the follow stays, as on Sharever")
        for call in (lambda: api.get(made.id), lambda: api.seen(made.id, 1),
                     lambda: api.link_world(WORLD, made.id, revision=1)):
            with self.assertRaises(ModsError) as caught:
                call()
            self.assertEqual(caught.exception.code, "not_found")
        self.assertEqual(api.lists("following").lists, ())
        api.unfollow(made.id)
        self.assertNotIn(("me", made.id), self.server.follows)


class ClientChecks(unittest.TestCase):
    """Connect checks a profile first: what the server would refuse never leaves the PC."""

    def setUp(self):
        self.server = FakeModsServer()
        self.api = ModsApi(self.server.post)

    def never_sent(self, field, reason, key=None, **save):
        calls = len(self.server.calls)
        with self.assertRaises(ModsError) as caught:
            self.api.save(name="P", **save)
        self.assertEqual((caught.exception.field, caught.exception.reason, caught.exception.key), (field, reason, key))
        self.assertEqual(len(self.server.calls), calls, "refused on this PC")
        return caught.exception

    def test_every_rule_is_checked_before_sending(self):
        self.never_sent("mods", "empty", kind="mods")
        self.never_sent("settings", "not_allowed", kind="mods", mods=[S_PLUS], settings=Settings(ini=""))
        self.never_sent("settings", "missing", kind="settings")
        self.never_sent("settings.ini", "secret", "ServerAdminPassword", kind="settings",
                        settings=Settings(ini="[ServerSettings]\nServerAdminPassword=hunter2\n"))
        self.never_sent("settings.gameIni", "secret", "RCONEnabled", kind="world",
                        settings=Settings(game_ini="+RCONEnabled=True"))
        self.never_sent("settings.ini", "remote_url", "CustomDynamicConfigUrl", kind="settings",
                        settings=Settings(ini="CustomDynamicConfigUrl=x"))
        self.never_sent("settings.ini", "remote_url", "Motd", kind="settings", settings=Settings(ini="Motd=HTTPS://x"))
        self.never_sent("settings.ini", "too_big", kind="settings", settings=Settings(ini="é" * 110_000))
        self.never_sent("settings.mapId", "map", kind="world", settings=Settings(map_id="The Island"))
        self.never_sent("kind", "kind", kind="pack", mods=[S_PLUS])

    def test_a_body_over_450_kb_is_refused_on_this_pc(self):
        calls = len(self.server.calls)
        with self.assertRaises(ModsError) as caught:   # each text fits its 204,800 bytes; the body as sent doesn't
            # (counted in UTF-8 bytes as sent, so it takes two full texts and a long description to pass 450 KB)
            self.api.save(name="Big", kind="settings", description="é" * 30_000,
                          settings=Settings(ini="é" * 100_000, game_ini="€" * 68_000))
        self.assertEqual(caught.exception.code, "payload_too_large")
        self.assertEqual(len(self.server.calls), calls)

    def test_refusals_have_clear_words(self):
        error = self.never_sent("settings.ini", "secret", "ServerPassword", kind="settings",
                                settings=Settings(ini="ServerPassword=x"))
        self.assertEqual(mods_parts.refusal_words(error), "ServerPassword can’t be shared: passwords and RCON settings "
                                                         "stay on the host PC. Take that line out, then try again.")
        server_said = ModsError.from_answer(400, {"error": "invalid_request", "field": "settings.ini"})
        self.assertEqual(mods_parts.refusal_words(server_said), mods_parts.SETTINGS_REFUSED)
        self.assertIn("Game.ini is longer than 200 KB", mods_parts.refusal_words(
            ModsError("invalid_request", field="settings.gameIni", reason="too_big")))
        self.assertEqual(mods_parts.refusal_words(ModsError("payload_too_large")), mods_parts.TOO_BIG_TO_SHARE)
        self.assertIsNone(mods_parts.refusal_words(ModsError("network")))

    def test_a_library_profile_becomes_a_shared_one(self):
        profile = ark_profiles.read("", "ActiveMods=731604991,839162288\n[ServerSettings]\nXPMultiplier=2.0\n")
        profile = ark_profiles.replace(profile, map_id="Ragnarok", kind="world")
        mods, ini, game, map_id = ark_profiles.shared_parts(profile, "world")
        self.assertEqual([mod[0] for mod in mods], ["731604991", "839162288"])
        self.assertIn("XPMultiplier=2.0", ini)
        self.assertNotIn("ActiveMods", ini, "the mods travel as mods")
        self.assertEqual(map_id, "Ragnarok")
        self.assertEqual(ark_profiles.shared_parts(profile, "settings")[0], ())
        self.assertIsNone(ark_profiles.shared_parts(profile, "settings")[3])
        self.assertEqual(ark_profiles.shared_parts(profile, "mods")[1:], (None, None, None))


class ProfilesOnTheModsPage(Base):
    def test_a_new_settings_profile_is_made_saved_and_shown_with_its_kind(self):
        with mock.patch.object(mods_dialogs.NewListDialog, "ask", return_value=("Boosted rates", "settings")):
            self.view.start_list()
        screen = self.view.screen
        self.assertIn("Settings", screen.count.text())
        self.assertIsNotNone(screen.settings_card)
        self.assertTrue(screen.add.isHidden(), "a settings profile holds no mods")
        self.assertFalse(screen.save.isEnabled())
        screen.settings_card.texts["ini"].setPlainText(INI)
        self.assertTrue(screen.save.isEnabled())
        screen.save.click()
        stored, = self.server.lists.values()
        self.assertEqual((stored["kind"], stored["mods"], stored["settings"]), ("settings", [], {"ini": INI, "gameIni": ""}))
        self.view.close_list()
        self.view.show_tab("mine")
        card, = self.cards("mine")
        self.assertRegex(card.line.text(), r"^Settings only · saved (today \d\d:\d\d|\d+\u00a0Dec)$")
        self.assertIn("Use in a world", card.buttons)

    def test_the_new_list_dialog_offers_three_kinds(self):
        dialog = mods_dialogs.NewListDialog(None, "New list", "Create")
        self.assertEqual(list(dialog.kinds), ["mods", "world", "settings"])
        dialog.field.setText("Weekend")
        dialog.kinds["world"].click()
        self.assertEqual(dialog.value(), ("Weekend", "world"))

    def test_a_secret_is_refused_with_clear_words_and_never_sent(self):
        made = self.api.save(name="Rates", kind="settings", settings=Settings(ini=INI))
        self.view.show_tab("mine")
        self.view.open_list(self.cards("mine")[0].item)
        screen = self.view.screen
        self.assertEqual(screen.settings_card.texts["ini"].toPlainText(), INI)
        screen.settings_card.texts["ini"].setPlainText(INI + "ServerAdminPassword=hunter2\n")
        calls = len(self.server.calls)
        screen.save.click()
        self.assertIn("ServerAdminPassword can’t be shared", screen.note.text.text())
        self.assertFalse([path for path, _ in self.server.calls[calls:] if path == "modlists/save"])
        self.assertEqual(self.server.lists[made.id]["revision"], 1)

    def test_a_world_profile_edits_mods_map_and_settings_together(self):
        made = self.api.save(name="Whole", kind="world", mods=[S_PLUS],
                             settings=Settings(ini=INI, map_id="TheIsland"))
        self.view.show_tab("mine")
        self.view.open_list(self.cards("mine")[0].item)
        screen = self.view.screen
        self.assertIn("World profile", screen.count.text())
        self.assertFalse(screen.add.isHidden())
        self.assertEqual(screen.settings_card.map.text(), "TheIsland")
        screen.add_mod(SimpleNamespace(id=PRIMAL.id, title=PRIMAL.label))
        screen.settings_card.map.setText("Ragnarok")
        screen.save.click()
        stored = self.server.lists[made.id]
        self.assertEqual((stored["revision"], [m["id"] for m in stored["mods"]], stored["settings"]["mapId"]),
                         (2, [S_PLUS.id, PRIMAL.id], "Ragnarok"))

    def test_what_changed_lists_settings_lines_too(self):
        made = self.api.save(name="Rates", kind="settings", settings=Settings(ini=INI))
        self.api.save(name="Rates", kind="settings", list_id=made.id, expected_revision=1,
                      settings=Settings(ini="[ServerSettings]\nXPMultiplier=3.0\nTamingSpeedMultiplier=5\n"))
        full = self.api.get(made.id)
        dialog = mods_list.WhatChanged(None, self.view.model, full, 1, 2)
        self.assertEqual([(key, what) for _file, key, _words, what in dialog.setting_changes],
                         [("XPMultiplier", "Changed"), ("TamingSpeedMultiplier", "Added"),
                          ("HarvestAmountMultiplier", "Removed")])
        self.assertEqual(dialog.status.text.text(), "")

    def test_copies_keep_the_kind_and_settings(self):
        made = self.api.save(name="Rates", kind="settings", settings=Settings(ini=INI))
        self.view.model.save_copy(full=self.api.get(made.id))
        copy = next(item for item in self.server.lists.values() if item["id"] != made.id)
        self.assertEqual((copy["kind"], copy["settings"], copy["forkedFrom"]), ("settings", {"ini": INI}, made.id))


class ProfileSite:
    """worlds/get and worlds/update as social.call answers them, with the world's map, settings and INI lines. A
    setting it gets replaces that one, null takes it away, the others stay."""

    def __init__(self):
        self.world = {"worldId": WORLD, "revision": 4, "role": "owner", "canEdit": True, "mapId": "TheIsland",
                      "mods": [S_PLUS.to_json()], "iniOverrides": "[ServerSettings]\nXPMultiplier=1.0\n",
                      "gameIniOverrides": "", "settings": {}}
        self.calls, self.stale = [], 0

    def call(self, path, body, callback, _words=""):
        self.calls.append((path, body))
        if path == "worlds/get":
            callback(dict(self.world), None, None)
        elif self.stale:
            self.stale -= 1
            self.world["revision"] += 1
            callback(None, "The world changed.", "stale_revision")
        elif body["expectedRevision"] != self.world["revision"]:
            callback(None, "The world changed.", "stale_revision")
        else:
            settings = {**self.world["settings"], **body.get("settings", {})}
            self.world.update({key: value for key, value in body.items() if key not in ("worldId", "expectedRevision")})
            self.world["settings"] = {key: value for key, value in settings.items() if value is not None}
            self.world["revision"] += 1
            callback({"revision": self.world["revision"]}, None, None)
        return True


class ProfilesInAWorld(Base):
    def setUp(self):
        super().setUp()
        self.site = ProfileSite()
        self.view.model._world_call = self.site.call

    def test_a_settings_profile_shows_a_preview_then_changes_only_the_worlds_settings(self):
        made = self.api.save(name="Boosted", kind="settings", settings=Settings(ini=INI, game_ini=GAME_INI))
        self.view.use_in_world(self.api.get(made.id))
        dialog = self.last(mods_kinds.UseProfileInWorld)
        self.assertEqual([path for path, _ in self.site.calls], ["worlds/get"], "a preview, nothing changed yet")
        lines = [line.text.text() for line in dialog.findChildren(mods_parts.NoteLine) if line.text.text()]
        self.assertIn("Settings: 3 changes.", lines)
        self.assertIn("Experience: 1 → 2\nHarvest amount: 1 → 3\nBaby growth speed: 1 → 10", lines)
        self.assertFalse(dialog.sync_rows, "a settings profile links nothing")
        dialog.confirm_button.click()
        self.assertEqual(self.site.calls[-1], ("worlds/update", {
            "worldId": WORLD, "expectedRevision": 4, "iniOverrides": "", "settings": {
                "XPMultiplier": 2.0, "HarvestAmountMultiplier": 3.0, "BabyMatureSpeedMultiplier": 10.0}}),
            "typed settings (0.5.5), and the world's old line of one of them goes")
        self.assertEqual(self.server.worlds[WORLD], {}, "no worlds/modlist for a settings profile")
        self.assertEqual(self.toasts[-1][0], "Settings set")

    def test_a_world_profile_sets_mods_settings_and_map_then_links(self):
        made = self.api.save(name="Whole", kind="world", mods=[PRIMAL, ETERNAL],
                             settings=Settings(ini=INI, map_id="Ragnarok"))
        self.view.use_in_world(self.api.get(made.id))
        dialog = self.last(mods_kinds.UseProfileInWorld)
        lines = [line.text.text() for line in dialog.findChildren(mods_parts.NoteLine) if line.text.text()]
        self.assertIn("Mods: 2 mods instead of 1.", lines)
        self.assertIn("Map: TheIsland → Ragnarok. The world plays this map from its next start.", lines)
        self.assertIn("1 mod would go: Structures Plus", " ".join(lines))
        dialog.sync_rows["pinned"].click()
        with mock.patch.object(mods_kinds, "ask_world_removal", return_value="remove") as asked:
            dialog.confirm_button.click()
        self.assertEqual(asked.call_args.args[2], {S_PLUS.id: S_PLUS.label})
        path, body = self.site.calls[-1]
        self.assertEqual((path, body["mapId"], [m["id"] for m in body["mods"]], body["settings"]),
                         ("worlds/update", "Ragnarok", [PRIMAL.id, ETERNAL.id],
                          {"XPMultiplier": 2.0, "HarvestAmountMultiplier": 3.0}))
        self.assertEqual(self.server.worlds[WORLD], {"modlistId": made.id, "modlistRevision": 1,
                                                     "modlistSync": "pinned"})

    def test_a_world_changed_meanwhile_is_never_written_over(self):
        made = self.api.save(name="Boosted", kind="settings", settings=Settings(ini=INI))
        self.view.use_in_world(self.api.get(made.id))
        dialog = self.last(mods_kinds.UseProfileInWorld)
        self.site.stale = 1
        dialog.confirm_button.click()
        self.assertEqual([path for path, _ in self.site.calls], ["worlds/get", "worlds/update", "worlds/get"],
                         "the preview is read again, nothing is sent blind")
        self.assertEqual(dialog.reply["revision"], 5)
        dialog.confirm_button.click()
        self.assertEqual(self.site.calls[-1][1]["expectedRevision"], 5)

    def test_owner_only_and_too_long_and_not_yet(self):
        made = self.api.save(name="Boosted", kind="settings", settings=Settings(ini=INI))
        full = self.api.get(made.id)
        self.site.world["role"] = "admin"
        self.view.use_in_world(full)
        dialog = self.last(mods_kinds.UseProfileInWorld)
        self.assertEqual(dialog.status.text.text(), mods_page.OWNER_ONLY)
        self.assertFalse(dialog.confirm_button.isEnabled())
        long = mods_api.ModList.read({**self.server.full(self.server.lists[made.id]),
                                      "settings": {"ini": "a=" + "b" * (mods_api.WORLD_INI_MAX + 1)}})
        failed = []
        self.view.model.use_profile_in_world(WORLD, long, 4, None, failed.append)
        self.assertEqual(failed, [mods_page.TOO_LONG_FOR_WORLD])
        self.features.overrides = False
        self.view.use_in_world(full)
        dialog = self.last(mods_kinds.UseProfileInWorld)
        self.assertEqual(dialog.status.text.text(), mods_kinds.NOT_YET)
        self.assertFalse(dialog.confirm_button.isEnabled())


class SharingFromTheLibrary(Base):
    def profile(self, text):
        return ark_profiles.replace(ark_profiles.read("", text), kind="settings", name="Rates")

    def test_share_makes_a_private_profile_then_opens_share(self):
        self.assertTrue(mods_kinds.share_profile(None, self.ctx, self.profile(INI), self.ctx.toast,
                                                 model=self.view.model))
        stored, = self.server.lists.values()
        self.assertEqual((stored["kind"], stored["name"], stored["visibility"]), ("settings", "Rates", "private"))
        self.assertIn("XPMultiplier=2.0", stored["settings"]["ini"])
        self.assertIsInstance(self.dialogs[-1], mods_dialogs.ShareDialog)

    def test_secrets_are_refused_before_anything_is_sent(self):
        profile = ark_profiles.replace(self.profile(INI), other=(("GameUserSettings.ini", "ServerSettings",
                                                                  "RCONPort", "27020"),))
        calls = len(self.server.calls)
        self.assertFalse(mods_kinds.share_profile(None, self.ctx, profile, self.ctx.toast, model=self.view.model))
        self.assertEqual(self.toasts[-1], ("Rates can’t be shared", "RCONPort can’t be shared: passwords and RCON "
                                                                    "settings stay on the host PC. Take that line out, "
                                                                    "then try again."))
        self.assertEqual(len(self.server.calls), calls)

    def test_not_live_says_so(self):
        self.features.live = False
        self.assertFalse(mods_kinds.share_profile(None, self.ctx, self.profile(INI), self.ctx.toast,
                                                  model=self.view.model))
        self.assertEqual(self.toasts[-1], ("Not on Sharever yet", mods_kinds.NOT_LIVE))

    def test_the_library_has_share_only_when_it_can(self):
        with tempfile.TemporaryDirectory() as folder:
            library = ark_profiles.Library(Path(folder))
            library.save(self.profile(INI), "settings", "Rates")
            shared = []
            dialog = profiles_view.LibraryDialog(None, library, share=lambda p, n: shared.append((p.kind, n)))
            share = next(control for control in dialog.findChildren(type(dialog.confirm_button))
                         if control.text() == "Share")
            share.click()
            self.assertEqual(shared, [("settings", "Rates")])
            plain = profiles_view.LibraryDialog(None, library)
            self.assertFalse([c for c in plain.findChildren(type(dialog.confirm_button)) if c.text() == "Share"])


class NoLongerShared(Base):
    def followed(self, open_it=True):
        made, code = self.friends_list(mods=(PRIMAL, S_PLUS))
        self.api.follow(share_code=code)
        self.view.show_tab("following")
        if open_it:   # reading the whole list keeps it on this PC
            self.view.model.get(made.id, lambda _full: None)
        return made

    def delete_as_owner(self, list_id):
        self.server.user = "friend"
        ModsApi(self.server.post).delete(list_id)
        self.server.user = "me"

    def test_a_deleted_list_says_no_longer_shared_with_save_a_copy_and_remove(self):
        made = self.followed()
        self.delete_as_owner(made.id)
        self.view.model.load("following")
        card, = self.cards("following")
        self.assertEqual(card.badge.text.text(), "No longer shared")
        self.assertIn("it isn’t shared with you any more", card.line.text())
        self.assertEqual(list(card.buttons), ["Save a copy", "Remove", "More"])
        self.assertIsNone(card.open_, "nothing to open on Sharever")
        card.buttons["Save a copy"].click()
        copy, = self.server.lists.values()
        self.assertEqual((copy["name"], [m["id"] for m in copy["mods"]], copy["forkedFrom"]),
                         ("Bence’s Primal pack (copy)", [PRIMAL.id, S_PLUS.id], None))
        self.cards("following")[0].buttons["Remove"].click()
        self.assertEqual(self.confirms[-1], ("Remove Bence’s Primal pack?", "Remove"))
        self.assertNotIn(("me", made.id), self.server.follows)
        self.assertEqual(self.view.states["following"].title.text(), "Not following anything yet")

    def test_without_a_kept_copy_only_remove(self):
        made = self.followed(open_it=False)
        self.delete_as_owner(made.id)
        self.view.model.load("following")
        card, = self.cards("following")
        self.assertEqual(list(card.buttons), ["Remove", "More"])

    def test_a_list_made_private_offers_save_a_copy_and_remove(self):
        made = self.followed()
        self.new_revision(made.id, (PRIMAL, S_PLUS, ETERNAL))
        self.server.lists[made.id]["visibility"] = "private"
        self.view.model.load("following")
        card, = self.cards("following")
        self.assertEqual(card.badge.text.text(), "No longer shared")
        self.assertEqual(list(card.buttons), ["Save a copy", "Remove", "More"])

    def test_a_network_failure_never_marks_a_list_gone(self):
        made = self.followed()
        self.server.fail["modlists/get"] = (500, {"error": "server_error"})
        self.server.follows.pop(("me", made.id))   # missing from Following, and sharever.app can't say why
        self.view.model.load("following")
        self.assertEqual(self.view.model.gone, set())

    def test_the_kept_lists_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = mods_follow.FollowCache(Path(folder) / mods_follow.CACHE_FILE)
            cache.loaded = True
            made, code = self.friends_list(mods=(PRIMAL,))
            self.api.follow(share_code=code)
            cache.remember(self.api.get(made.id))
            cache.write(dict(cache.docs))
            again = mods_follow.FollowCache(cache.path)
            again.merge(again.read())
            kept = again.whole(made.id)
            self.assertEqual((kept.name, kept.mods, kept.gone), ("Bence’s Primal pack", (PRIMAL,), True))
            (Path(folder) / mods_follow.CACHE_FILE).write_text("{broken", encoding="utf-8")
            self.assertEqual(again.read(), {})

    def test_an_older_revision_never_replaces_the_kept_newest(self):
        made = self.followed()
        self.new_revision(made.id, (PRIMAL, S_PLUS, ETERNAL))
        self.view.model.get(made.id, lambda _full: None)
        self.view.model.get(made.id, lambda _full: None, revision=1)
        self.assertEqual(self.view.model.cache.whole(made.id).revision, 2)


class WorldFollowCard(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(follow_view, "read_later", now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def linked(self, sync="follow", newer=True):
        made, code = self.friends_list(mods=(PRIMAL, S_PLUS))
        self.api.follow(share_code=code)
        self.api.link_world(WORLD, made.id, revision=1, sync=sync)
        if newer:
            self.new_revision(made.id, (PRIMAL, S_PLUS, ETERNAL))
        return made

    def card(self):
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        holder = QWidget()   # as on the world's Mods tab: the card sits in its layout before it reads
        self.addCleanup(holder.deleteLater)
        card = follow_view.FollowCard(self.ctx, WORLD, model=self.view.model)
        QVBoxLayout(holder).addWidget(card)
        card.read(self.api)
        return card

    def test_a_newer_revision_shows_new_version_and_what_changed(self):
        self.linked()
        card = self.card()
        self.assertFalse(card.isHidden())
        self.assertEqual((card.pill.text.text(), card.title.text()), ("New version", "Bence’s Primal pack: a newer version is available"))
        self.assertIn("This world uses an older version of this list.", card.line.tip_text)
        self.assertNotRegex(card.title.text() + card.line.tip_text, r"(?i)revision|\d")
        card.look.click()
        dialog = self.last(mods_list.WhatChanged)
        self.assertEqual((dialog.old, dialog.new), (1, 2))
        self.assertEqual([(kind, entry.id) for kind, entry, _ in dialog.lines], [("added", ETERNAL.id)])

    def test_pinned_keeps_its_version_and_up_to_date_says_so(self):
        self.linked(sync="pinned")
        card = self.card()
        self.assertEqual(card.pill.text.text(), "Kept on this version")
        self.assertFalse(card.look.isHidden())
        self.server.worlds[WORLD] = {}
        self.linked(newer=False)
        card = self.card()
        self.assertEqual(card.pill.text.text(), "Up to date")
        self.assertTrue(card.look.isHidden())

    def test_a_gone_list_says_the_world_keeps_its_mods(self):
        made = self.linked()
        self.server.user = "friend"
        ModsApi(self.server.post).delete(made.id)
        self.server.user = "me"
        card = self.card()
        self.assertEqual(card.pill.text.text(), "No longer shared")
        self.assertEqual(card.line.tip_text, "This world keeps its own mods.")

    def test_no_link_shows_nothing(self):
        self.assertTrue(self.card().isHidden())
        self.server.worlds.pop(WORLD)
        self.assertTrue(self.card().isHidden())

    def test_a_crash_while_reading_leaves_the_card_hidden(self):
        """Anything that goes wrong (not only a ModsError) ends the read: the card stays hidden."""
        self.linked()
        with mock.patch.object(follow_view, "look", side_effect=RuntimeError("odd")):
            card = self.card()
        self.assertTrue(card.isHidden())
        self.assertIsNone(card.found)


class StartSite:
    """social for Start: worlds/get, worlds/update and the start request, in the order asked."""

    def __init__(self, server):
        self.server = server
        self.client = SimpleNamespace(mods_post=server.post)
        self.features = SimpleNamespace(has=lambda name: name == "modlists")
        self.revision, self.mods, self.calls, self.stale, self.status = 7, [S_PLUS.to_json()], [], 0, "stopped"
        self.fail_update = None

    def call(self, path, body, callback, _words=""):
        self.calls.append((path, body))
        if path == "worlds/get":
            callback({"worldId": WORLD, "revision": self.revision, "role": "owner", "canEdit": True,
                      "mods": list(self.mods)}, None, None)
        elif self.fail_update:
            callback(None, "Sharever is busy.", self.fail_update)
        elif self.stale:
            self.stale -= 1
            self.revision += 1
            callback(None, "The world changed.", "stale_revision")
        else:
            self.revision += 1
            self.mods = body["mods"]
            callback({"revision": self.revision}, None, None)
        return True

    def request_world_code(self, world_id, action, callback):
        self.calls.append(("start", world_id))
        return True


class FollowAtStart(unittest.TestCase):
    WORLD_ROW = {"worldId": WORLD, "name": "Primal Sunday", "role": "owner", "status": "stopped",
                 "hostIsThisDevice": True, "hostDeviceId": "me"}

    def setUp(self):
        patcher = mock.patch.object(follow_view, "read_later", now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = FakeModsServer(friends={"friend"})
        self.server.names["friend"] = "Bence"
        self.server.worlds[WORLD] = {}
        self.api = ModsApi(self.server.post)
        self.social = StartSite(self.server)
        self.toasts = []
        self.ctx = SimpleNamespace(social=self.social, toast=lambda *words: self.toasts.append(words), crew=None)
        made = self.api.save(name="Pack", mods=[S_PLUS])
        code, _ = self.api.share(made.id)
        self.server.lists[made.id]["owner"] = "friend"
        self.api.follow(share_code=code)
        self.list_id = made.id

    def link(self, sync="follow"):
        self.api.link_world(WORLD, self.list_id, revision=1, sync=sync)

    def newer(self):
        item = self.server.lists[self.list_id]
        item["revision"] += 1
        item["mods"] = [S_PLUS.to_json(), PRIMAL.to_json()]
        item["history"][item["revision"]] = {"description": "", "mods": item["mods"], "settings": None}

    def run_step(self, world=None):
        done = []
        took = follow_view.before_start(SimpleNamespace(), self.ctx, world or self.WORLD_ROW, "request",
                                        lambda: done.append(1))
        return took, done

    def test_a_newer_revision_goes_in_before_the_start_then_the_link_moves(self):
        self.link()
        self.newer()
        took, done = self.run_step()
        self.assertTrue(took)
        self.assertEqual(done, [1], "the world always starts")
        self.assertEqual([path for path, _ in self.social.calls], ["worlds/get", "worlds/update"])
        self.assertEqual(self.social.calls[1][1], {"worldId": WORLD, "expectedRevision": 7, "mods": [
            {"id": S_PLUS.id, "label": S_PLUS.label, "enabled": True},
            {"id": PRIMAL.id, "label": PRIMAL.label, "enabled": True}]})
        self.assertEqual(self.server.worlds[WORLD]["modlistRevision"], 2)
        self.assertEqual(self.server.worlds[WORLD]["modlistSync"], "follow")
        self.assertEqual(self.toasts[-1][0], "Pack: the new version is in")

    def test_pinned_never_moves_and_the_newest_needs_nothing(self):
        self.link(sync="pinned")
        self.newer()
        took, done = self.run_step()
        self.assertEqual((took, done), (True, [1]))
        self.assertEqual(self.social.calls, [])
        self.assertEqual(self.server.worlds[WORLD]["modlistRevision"], 1)
        self.server.worlds[WORLD] = {}
        self.link()
        self.server.worlds[WORLD]["modlistRevision"] = 2
        took, done = self.run_step()
        self.assertEqual((done, self.social.calls), ([1], []))

    def test_never_while_it_runs_and_only_on_the_host_for_its_owner(self):
        self.link()
        self.newer()
        for world, mode in (({**self.WORLD_ROW, "status": "running"}, "request"),
                            ({**self.WORLD_ROW, "role": "admin"}, "request"),
                            ({**self.WORLD_ROW, "hostIsThisDevice": False}, "request")):
            with self.subTest(world=world):
                self.assertFalse(follow_view.before_start(SimpleNamespace(), self.ctx, world, mode, lambda: None))
        self.assertTrue(follow_view.applies({**self.WORLD_ROW, "hostIsThisDevice": False}, "here"))
        self.assertEqual(self.social.calls, [])

    def test_a_deleted_list_never_breaks_the_world(self):
        self.link()
        del self.server.lists[self.list_id]
        took, done = self.run_step()
        self.assertEqual((took, done, self.social.calls), (True, [1], []))
        self.assertEqual(self.social.mods, [S_PLUS.to_json()], "the world keeps its own mods")

    def test_a_world_changed_meanwhile_is_read_again_once(self):
        self.link()
        self.newer()
        self.social.stale = 1
        took, done = self.run_step()
        self.assertEqual([path for path, _ in self.social.calls], ["worlds/get", "worlds/update"] * 2)
        self.assertEqual(done, [1])
        self.assertEqual(self.server.worlds[WORLD]["modlistRevision"], 2)

    def test_a_failure_starts_the_world_with_its_mods_and_says_so(self):
        self.link()
        self.newer()
        self.social.fail_update = "forbidden"
        took, done = self.run_step()
        self.assertEqual(done, [1])
        self.assertEqual(self.server.worlds[WORLD]["modlistRevision"], 1, "the link stays on what the world has")
        self.assertEqual(self.toasts[-1][0], "Pack stays on its older version")
        self.server.offline = True
        took, done = self.run_step()
        self.assertEqual((took, done), (True, [1]))

    def test_without_the_shared_lists_nothing_waits(self):
        self.social.features = SimpleNamespace(has=lambda name: False)
        self.assertEqual(self.run_step()[0], False)

    def test_worlds_start_runs_the_step_first_then_starts(self):
        from sharever_connect.views import web_worlds
        self.link()
        self.newer()
        worlds = web_worlds.WebWorlds(self.ctx, None)
        with mock.patch.object(web_worlds, "start_plan", return_value=("request", "")):
            worlds.start(dict(self.WORLD_ROW))
        self.assertEqual([path for path, *_ in self.social.calls], ["worlds/get", "worlds/update", "start"])
        self.assertIn(WORLD, worlds.starting)

    def test_worlds_start_starts_at_once_when_there_is_nothing_to_do(self):
        from sharever_connect.views import web_worlds
        worlds = web_worlds.WebWorlds(self.ctx, None)
        with mock.patch.object(web_worlds, "start_plan", return_value=("request", "")):
            worlds.start(dict(self.WORLD_ROW))
        self.assertEqual([path for path, *_ in self.social.calls], ["start"])


if __name__ == "__main__":
    unittest.main()
