"""0.5.0 security: settings that come from somewhere else. One secret-key pattern for every way out (Keep with the
world, sharing or saving a profile, importing a server), and Game Studio's own INI check before a shared,
community or library profile goes into a world: a profile carrying a password, a key, a web address or a line the
host can't apply is refused and nothing is written. Also: a world id only becomes part of a file name when it is a
UUID. Local fakes only."""

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect import ark_profiles, ini_safety, mods_api, travel
from sharever_connect.ini_safety import ini_problem, is_secret, profile_problem, secret_names
from sharever_connect.mods_api import ModsError, Settings, settings_problem
from sharever_connect.views import create_world, local_lines, mods_kinds, mods_parts
from tests.test_mods_follow import INI, ProfileSite
from tests.test_mods_page import WORLD, Base
from tests.test_travel_ini import applied

MOD_SECTION = ("[AwesomeTeleporters]\nTeleportCooldown=30\nApiKey=ak_live_123\nLicenseKey=LK-999\nMysqlPass=pw1\n"
               "DbPass=pw2\nAuthKey=au3\nWebhook=wh4\nBotKey=bk5\n")
BAD_LINES = (("[ServerSettings]\nServerAdminPassword=hunter2\n", "secret", "ServerAdminPassword"),
             ("[ServerSettings]\nRCONEnabled=True\n", "secret", "RCONEnabled"),
             ("[ServerSettings]\nBanListURL=x\n", "remote_url", "BanListURL"),
             ("[MessageOfTheDay]\nMessage=see http://evil.example\n", "remote_url", "Message"),
             ("[AwesomeTeleporters]\nApiKey=ak_live_123\n", "secret", "ApiKey"),
             ("[Discord]\nWebhook=wh\n", "secret", "Webhook"),
             ("[ServerSettings]\nPort=7777\n", "host_owned", "Port"),
             ("[SessionSettings]\nSessionName=Mine\n", "host_owned", "SessionName"),
             ("[ServerSettings]\nthis is not a setting\n", "malformed", "this is not a setting"),
             ("[ServerSettings]\nXPMultiplier=2\nXPMultiplier=3\n", "repeated", "XPMultiplier"),
             ("[ServerSettings]\nXPMultiplier=2\x00\n", "malformed", "XPMultiplier=2?"))


class SecretPattern(unittest.TestCase):
    def test_secret_keys_and_real_settings(self):
        for key in ("ServerPassword", "ServerAdminPassword", "SpectatorPassword", "RCONPort", "rcon_password",
                    "ApiKey", "LicenseKey", "MysqlPass", "DbPass", "DBPWD", "AuthKey", "Webhook", "BotKey",
                    "DiscordToken", "ClientSecret", "BanListURL", "credentials", "+ApiKey", "AuthToken"):
            self.assertTrue(is_secret(key), key)
        for key in ("XPMultiplier", "PassiveTameIntervalMultiplier", "bPassiveDefensesDamageRiderlessDinos",
                    "TeleportCooldown", "AutoSavePeriodMinutes", "DifficultyOffset", "MaxPlayers", "ActiveMods"):
            self.assertFalse(is_secret(key), key)
        for module in (travel, ark_profiles):
            self.assertIs(module.is_secret, is_secret, "one check, not three")

    def test_names_only_never_values(self):
        self.assertEqual(secret_names([MOD_SECTION, "[x]\napikey=other\n"]),
                         ["ApiKey", "LicenseKey", "MysqlPass", "DbPass", "AuthKey", "Webhook", "BotKey"])


class TheHostsOwnCheck(unittest.TestCase):
    def test_each_kind_of_bad_line_is_named(self):
        for text, reason, what in BAD_LINES:
            with self.subTest(text=text):
                self.assertEqual(ini_problem(text, True), (reason, what))
                self.assertEqual(profile_problem(text, "")[1:], (reason, what))

    def test_good_profiles_pass(self):
        self.assertIsNone(profile_problem(INI, "[/script/shootergame.shootergamemode]\nBabyMatureSpeedMultiplier=10\n"))
        self.assertIsNone(profile_problem("[ServerSettings]\nActiveMods=731604991\n; a comment\n", ""))
        self.assertEqual(profile_problem("", "[ServerSettings]\nActiveMods=1\n")[1:], ("host_owned", "ActiveMods"))

    def test_sharing_or_saving_a_profile_with_a_mod_secret_is_refused_here(self):
        problem = settings_problem("settings", (), Settings(ini=MOD_SECTION))
        self.assertEqual(problem, ("settings.ini", "secret", "ApiKey"))
        sent = []
        api = mods_api.ModsApi(lambda path, body, limit=None: sent.append(body))
        with self.assertRaises(ModsError) as caught:
            api.save(name="P", kind="settings", settings=Settings(ini="[ServerSettings]\nPort=7777\n"))
        self.assertEqual((caught.exception.reason, caught.exception.key), ("host_owned", "Port"))
        self.assertEqual(sent, [], "nothing left the PC")
        self.assertIn("Port is set by the host PC itself", mods_parts.refusal_words(caught.exception))

    def test_an_imported_server_leaves_mod_secrets_out(self):
        profile = ark_profiles.read("GameUserSettings.ini", "[ServerSettings]\nXPMultiplier=2\n" + MOD_SECTION)
        kept = {key for _section, pairs in profile.sections for key, _value in pairs}
        kept |= {key for _file, _section, key, _value in profile.other}
        self.assertEqual(kept & {"ApiKey", "LicenseKey", "MysqlPass", "DbPass", "AuthKey", "Webhook", "BotKey"},
                         set())
        self.assertIn("TeleportCooldown", kept)
        left = {what for what, _why in profile.left_out}
        self.assertLessEqual({"ApiKey", "MysqlPass", "Webhook"}, left)
        gus, game = ark_profiles.overrides(profile)
        self.assertNotIn("ak_live_123", gus + game)


class UseInAWorld(Base):
    """List "Use in a world" with a profile sharever.app holds: refused before worlds/update."""

    def setUp(self):
        super().setUp()
        self.site = ProfileSite()
        self.view.model._world_call = self.site.call

    def bad_profile(self, ini, game=""):
        made = self.api.save(name="Boosted", kind="settings", settings=Settings(ini=INI))
        stored = self.server.lists[made.id]   # changed on the server: an older client, or a hostile owner
        stored["settings"] = {"ini": ini, "gameIni": game}
        return self.api.get(made.id)

    def test_a_profile_carrying_a_refused_line_is_named_and_nothing_is_written(self):
        for text, reason, what in BAD_LINES[:8]:
            with self.subTest(text=text):
                self.site.calls.clear()
                full = self.bad_profile(text)
                self.view.use_in_world(full)
                dialog = self.last(mods_kinds.UseProfileInWorld)
                self.assertFalse(dialog.confirm_button.isEnabled())
                self.assertIn(what, dialog.status.text.text())
                # Nothing was pressed yet: the preview says what to do, not "Nothing was changed" (22 Dec, shot 21)
                self.assertIn("Remove that line from the profile to use it.", dialog.status.text.text())
                self.assertNotIn("Nothing was changed", dialog.status.text.text())
                dialog.accept()
                failed = []
                self.assertFalse(self.view.model.use_profile_in_world(WORLD, full, 4, None, failed.append))
                self.assertIn(what, failed[0])
                self.assertEqual([path for path, _ in self.site.calls], ["worlds/get"], "no worlds/update")
                self.assertNotIn("hunter2", repr(self.site.world))

    def test_a_good_profile_still_goes_in(self):
        full = self.bad_profile(INI)
        self.view.use_in_world(full)
        dialog = self.last(mods_kinds.UseProfileInWorld)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.confirm_button.click()
        self.assertEqual(self.site.calls[-1][0], "worlds/update")


class UseInAWorldPreview(Base):
    """22 Dec (shot 21): the preview listed the refused line as a change ("Added: Port = 7777"), said "Nothing was
    changed in the world" before anything was pressed, and a settings profile's When line spoke of mods. And the
    dialog always pre-picked the last world, whatever world it was opened for."""

    def setUp(self):
        super().setUp()
        self.site = ProfileSite()
        self.view.model._world_call = self.site.call

    bad_profile = UseInAWorld.bad_profile

    def lines(self, dialog):
        return [line.text.text() for line in dialog.what.findChildren(mods_parts.NoteLine) if line.text.text()]

    def test_a_refused_line_is_marked_refused_never_listed_as_a_change(self):
        full = self.bad_profile(INI + "Port=7777\nServerAdminPassword=hunter2\n")
        self.view.use_in_world(full)
        dialog = self.last(mods_kinds.UseProfileInWorld)
        lines = self.lines(dialog)
        self.assertIn("Refused: Port", lines)
        self.assertIn("Refused: ServerAdminPassword", lines, "a password line too, by its name only")
        self.assertFalse([line for line in lines if "7777" in line or "hunter2" in line], lines)
        self.assertTrue(any("Harvest amount: 1 → 3" in line for line in lines), lines)
        status = dialog.status.text.text()
        self.assertEqual(status, "GameUserSettings.ini: Port is set by the host PC itself. Remove that line from "
                                 "the profile to use it.")
        self.assertFalse(dialog.confirm_button.isEnabled())

    def test_a_settings_profile_says_nothing_about_mods_when(self):
        full = self.bad_profile(INI)
        self.view.use_in_world(full)
        dialog = self.last(mods_kinds.UseProfileInWorld)
        self.assertEqual(dialog.when_line.text.text(), "From the world’s next start.")
        self.assertIn("mods", mods_kinds.when_words("world"), "a world profile sets mods: it says so")

    def test_the_world_it_was_opened_for_is_the_one_picked(self):
        self.view.model._worlds = lambda: [("w-a", "Island Crew"), (WORLD, "Primal Sunday"), ("w-c", "Ragnarok Trio")]
        full = self.bad_profile(INI)
        dialog = mods_kinds.UseProfileInWorld(None, self.view.model, full, self.view.toast, world_id=WORLD)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual([key for key, row in dialog.world_rows.items() if row.isChecked()], [WORLD])
        self.assertEqual(dialog.chosen(), (WORLD, "Primal Sunday"))
        none = mods_kinds.UseProfileInWorld(None, self.view.model, full, self.view.toast)
        self.addCleanup(none.deleteLater)
        self.assertIsNone(none.chosen(), "several worlds and none given: the player picks")
        self.assertFalse(none.confirm_button.isEnabled())

    def test_a_world_that_cant_be_read_after_a_refused_preview_still_says_so(self):
        full = self.bad_profile("[ServerSettings]\nPort=7777\n")
        self.view.use_in_world(full)
        dialog = self.last(mods_kinds.UseProfileInWorld)
        dialog.refused(WORLD, "Connect couldn’t read the world.")   # once a method, then a flag of the same name
        self.assertEqual(dialog.status.text.text(), "Connect couldn’t read the world.")


class NewWorldLoadProfile(unittest.TestCase):
    def test_a_profile_with_a_refused_line_never_reaches_the_draft(self):
        said, before = [], create_world.Draft(name="A")
        sources = []   # the page's mod picker names where the settings came from (build26)
        page = SimpleNamespace(say_problem=said.append, draft=before,
                               mod_picker=SimpleNamespace(set_settings_source=sources.append))
        profile = ark_profiles.Profile(other=(("GameUserSettings.ini", "AwesomeTeleporters", "ApiKey", "x"),))
        self.assertFalse(create_world.CreateWorldView.take_profile(page, profile))
        self.assertIs(page.draft, before)
        self.assertIn("ApiKey", said[0])
        synced = []
        page.sync_controls = lambda: synced.append(1)
        good = ark_profiles.Profile(other=(("GameUserSettings.ini", "AwesomeTeleporters", "TeleportCooldown", "30"),))
        create_world.CreateWorldView.take_profile(page, good)
        self.assertEqual(synced, [1])
        self.assertEqual(sources, [""], "an import names no list as its settings source")


class KeepWithTheWorld(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_secret_lines_never_leave_and_their_names_are_listed(self):
        from tests.test_handover import WORLD_ID
        applied(self.root, "[ServerSettings]\nXPMultiplier=2\n" + MOD_SECTION, "", owned=[[], []])
        report = travel.local_lines(self.root)
        self.assertEqual([key for _i, _s, key, _v in report.entries], ["TeleportCooldown"])
        self.assertEqual(report.secrets, ("ApiKey", "LicenseKey", "MysqlPass", "DbPass", "AuthKey", "Webhook",
                                          "BotKey"))
        self.assertEqual(report.world_id, WORLD_ID)
        words = local_lines.secret_words(report)
        self.assertTrue(words.startswith("Never sent: ApiKey, LicenseKey, MysqlPass, DbPass, AuthKey, Webhook and "
                                         "1 more."))
        self.assertNotIn("ak_live", words)
        plan = travel.keep_plan(list(report.entries) + [(0, "AwesomeTeleporters", "ApiKey", "ak_live_123")], ("", ""))
        self.assertNotIn("ak_live_123", repr(plan["fields"]))
        self.assertEqual(plan["left_out"][0][1], "passwords, keys and tokens never leave this PC")

    def test_a_world_id_is_part_of_a_file_name_only_when_it_is_a_uuid(self):
        for bad in ("../../evil", "x/y", "C:\\x", "00000000-0000-0000-0000-00000000000g", "a" * 36):
            with self.subTest(bad=bad):
                applied(self.root, "[AwesomeTeleporters]\nTeleportCooldown=30\n", "", owned=[[], []], world_id=bad)
                self.assertIsNone(travel.applied_world(self.root))
                self.assertIsNone(travel.local_lines(self.root))
                self.assertIsNone(travel.local_lines(self.root, bad))
                with self.assertRaises(ValueError):
                    travel.settle_local(self.root, bad, "0" * 64, "left")
                shutil.rmtree(self.root / "studio")
        self.assertEqual(list(self.root.rglob("local-lines-*")), [])
        self.assertTrue(ini_safety.is_secret("x_password"))


if __name__ == "__main__":
    unittest.main()
