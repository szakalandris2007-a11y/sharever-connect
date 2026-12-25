"""0.5.3 security: one check says which INI lines hold a secret, also inside a structured value, without refusing a
real ARK or mod line. A world's own lines are saved past what was there already, but never past what sharever.app
refuses, and the words name the file and the key. Rewriting an INI text never cuts a value in two. Fakes only."""

import json
import tempfile
import unittest
from pathlib import Path

from sharever_connect import ark_client_settings, travel
from sharever_connect.ark_catalog import catalog
from sharever_connect.ark_profiles import section_values, without_key
from sharever_connect.ini_safety import ini_problem, is_secret, save_problem, secret_names, whole_lines
from sharever_connect.mods_api import Settings, settings_problem
from sharever_connect.server_preparation import edit_server_settings
from sharever_connect.views.settings_editor import EngramRow
from tests import test_quick26, test_zero_settings

GAME = "[/script/shootergame.shootergamemode]\n"
STRUCTURED = (
    'ConfigOverrideItemCraftingCosts=(ItemClassString="PrimalItem_WeaponStoneHatchet_C",BaseCraftingResourceRequirements='
    '((ResourceItemTypeString="PrimalItemResource_Thatch_C",BaseResourceRequirement=1.0,'
    'bCraftingRequireExactResourceType=false)))',
    'ConfigOverrideSupplyCrateItems=(SupplyCrateClassString="SupplyCrate_Level03_C",MinItemSets=1,MaxItemSets=1,'
    'NumItemSetsPower=1.0,bSetsRandomWithoutReplacement=true,ItemSets=((SetName="Keys",MinNumItems=1,MaxNumItems=2,'
    'NumItemsPower=1.0,SetWeight=1.0,bItemsRandomWithoutReplacement=true,ItemEntries=((EntryWeight=1.0,'
    'ItemClassStrings=("PrimalItemStructure_StorageBox_Small_C"),ItemsWeights=(1.0),MinQuantity=1.0,MaxQuantity=1.0,'
    'MinQuality=1.0,MaxQuality=1.0,bForceBlueprint=false,ChanceToBeBlueprintOverride=0.0)))))',
    'ConfigAddNPCSpawnEntriesContainer=(NPCSpawnEntriesContainerClassString="DinoSpawnEntriesBeach_C",NPCSpawnEntries='
    '((AnEntryName="Dodo Pack",EntryWeight=0.5,NPCsToSpawnStrings=("Dodo_Character_BP_C"))),NPCSpawnLimits='
    '((NPCClassString="Dodo_Character_BP_C",MaxPercentageOfDesiredNumToAllow=0.5)))',
    'NPCReplacements=(FromClassName="Dodo_Character_BP_C",ToClassName="Raptor_Character_BP_C")',
    'DinoSpawnWeightMultipliers=(DinoNameTag=Bronto,SpawnWeightMultiplier=1.0,OverrideSpawnLimitPercentage=true,'
    'SpawnLimitPercentage=0.5)',
    'HarvestResourceItemAmountClassMultipliers=(ClassName="PrimalItemResource_Wood_C",Multiplier=2.0)',
    'DinoClassDamageMultipliers=(ClassName="Rex_Character_BP_C",Multiplier=2.0)',
    'OverrideNamedEngramEntries=(EngramClassName="EngramEntry_Campfire_C",EngramHidden=false,EngramPointsCost=3,'
    'EngramLevelRequirement=3,RemoveEngramPreReq=false)',
    'EngramEntryAutoUnlocks=(EngramClassName="EngramEntry_TekReplicator_C",LevelToAutoUnlock=5)',
    'ConfigOverrideItemMaxQuantity=(ItemClassString="PrimalItemAmmo_ArrowTranq_C",Quantity=(MaxItemQuantity=100,'
    'bIgnoreMultiplier=true))',
    'LevelExperienceRampOverrides=(ExperiencePointsForLevel[0]=5,ExperiencePointsForLevel[1]=20)',
    'ItemStatClamps=(PreventOutOfTribePinCodeUse=1)')
SECRETS = ("MysqlPasswd", "AdminPasscode", "Passphrase", "AccessKey2", "ApiKey2", "access_key", "PinCode", "AdminPin",
           "PIN", "Passwords", "LicenceKey1")
FINE = ("HotKey1", "Hotkey2Enabled", "KeyItemsMultiplier", "PreventOutOfTribePinCodeUse", "PingLimit", "SpinSpeed",
        "PasswordProtected", "MonkeyDamage", "ClientKeybinds", "TurkeySpawnWeight")
NESTED = 'Link=(Name="x",RconPassword="abc",Token="t")'


class OneCheck(unittest.TestCase):
    def test_the_names_that_were_missing(self):
        for key in SECRETS:
            self.assertTrue(is_secret(key), key)
            self.assertTrue(is_secret("+" + key), key)
        for key in FINE:
            self.assertFalse(is_secret(key, "5"), key)

    def test_every_check_looks_inside_a_structured_value(self):
        for line in (NESTED, 'Link=((A=1,B=(Api_Key ="k")))', 'Link="(Name=1,Passcode=2)"', 'Link=("Token"="t")',
                     "MysqlPasswd=pw"):
            key, value = line.split("=", 1)
            text = f"[SomeMod]\nRate=2\n{line}\n"
            with self.subTest(line=line):
                self.assertTrue(is_secret(key, value))
                for gus in (True, False):
                    self.assertEqual(ini_problem(text, gus), ("secret", key))
                self.assertIn("never leave this PC", travel.line_problem(0, "SomeMod", key, value))
                self.assertEqual(secret_names([text]), [key])
                self.assertEqual([entry[2] for entry in travel.local_entries((text, ""), set())], ["Rate"])
                self.assertEqual(settings_problem("settings", (), Settings(ini=text)), ("settings.ini", "secret", key))
        self.assertFalse(is_secret("SetName", '(Name="Token",Note="Password=x, (Key)",Empty="",""="")'), "texts aren't names")

    def test_no_real_setting_is_refused(self):
        keys = set(catalog().settings)
        path = Path(travel.__file__).parent / "assets/ark-mod-settings-v2.json"
        for mod in json.loads(path.read_text("utf-8"))["mods"].values():
            keys |= {setting["key"] for setting in mod.get("settings") or () if setting.get("key")}
        self.assertGreater(len(keys), 400)
        self.assertEqual([key for key in keys if is_secret(key)], [])
        for line in STRUCTURED:
            with self.subTest(line=line[:40]):
                self.assertFalse(is_secret(*line.split("=", 1)))
                self.assertIsNone(ini_problem(GAME + line + "\n", False))
                self.assertIsNone(travel.line_problem(1, GAME.strip()[1:-1], *line.split("=", 1)))


class AWorldsOwnLines(unittest.TestCase):
    def test_what_was_there_stops_nothing(self):
        for line in ("ApiKey=ak", "XPMultiplier=2\nXPMultiplier=3", "not a setting", "Port=7777", NESTED):
            old = f"[ServerSettings]\n{line}\n[M]\nA=1\n"
            with self.subTest(line=line):
                self.assertIsNotNone(ini_problem(old, True))
                self.assertIsNone(save_problem(old, old.replace("A=1", "A=2"), True))
                self.assertEqual(save_problem("[M]\nA=1\n", old, True), ini_problem(old, True), "new there: refused")
        self.assertEqual(save_problem("[M]\nApiKey=1\n", "[M]\nApiKey=1\nBotKey=2\n", True), ("secret", "BotKey"))

    def test_what_sharever_app_refuses_is_named_wherever_it_came_from(self):
        for line, found in (("ServerPassword=x", ("secret", "ServerPassword")), ("+RCONPort=5", ("secret", "RCONPort")),
                            ("A=1\r-rconenabled=True", ("secret", "rconenabled")),
                            ("!BanListURL=x", ("remote_url", "BanListURL")),
                            (".Message=see https://x.example", ("remote_url", "Message"))):
            old = f"[ServerSettings]\nApiKey=1\n{line}\n[M]\nA=1\n"
            with self.subTest(line=line):
                self.assertEqual(save_problem(old, old + "B=2\n", True), found)


class ModForm(unittest.TestCase):
    tab, updates = test_quick26.WorldTabRows.tab, test_quick26.WorldTabRows.updates
    WORLD_INI = test_quick26.WorldTabRows.WORLD_INI

    def save(self, ini):
        tab = self.tab(iniOverrides=ini)

        def change(dialog):
            dialog.controls["TeleportCooldown"].setValue(90)
            return test_quick26.Dialog.DialogCode.Accepted
        self.answer = change
        tab.picker.row_of[test_quick26.TELEPORTERS.id].mod_settings.click()
        return self.updates()

    def test_an_old_line_the_app_doesnt_like_doesnt_block_the_save(self):
        ini = "[Discord]\nBotKey=bk\n[ServerSettings]\nXPMultiplier=2\nXPMultiplier=3\n" + self.WORLD_INI
        (body,) = self.save(ini)
        self.assertEqual(body["iniOverrides"], ini.replace("TeleportCooldown=30", "TeleportCooldown=90"))

    def test_a_line_sharever_app_refuses_is_named_and_nothing_is_sent(self):
        self.assertEqual(self.save("[ServerSettings]\nA=1\r+RCONPort=5\n" + self.WORLD_INI), [])
        self.assertTrue(any(toast[1].startswith("GameUserSettings.ini: RCONPort is a password, key or RCON line.")
                            for toast in self.toasts), self.toasts)


class EngramSave(test_zero_settings.Qt):
    tab = test_zero_settings.WorldEngramTests.tab

    def save(self, game_ini):
        tab = self.tab(gameIniOverrides=game_ini)
        tab.engram_row.choices[EngramRow.SAME].click()
        tab.engram_row.points_box.setValue(15)
        tab.engram_row.levels_box.setValue(4)
        tab.save.click()
        return tab, [body for path, body in self.calls if path == "worlds/update"]

    def test_a_line_sharever_app_refuses_is_named_and_nothing_is_sent(self):
        tab, sent = self.save("[Mod]\nWebURL=x\n")
        self.assertEqual(sent, [])
        self.assertEqual(self.toasts[-1][0], "Settings weren’t saved")
        self.assertTrue(self.toasts[-1][1].startswith("Game.ini: WebURL holds a web address."), self.toasts)
        self.assertTrue(tab.save.isEnabled(), "the change is still there")

    def test_an_old_line_the_app_doesnt_like_doesnt_block_the_save(self):
        _tab, sent = self.save("[Mod]\nBotKey=x\n")
        self.assertIn("BotKey=x", sent[0]["gameIniOverrides"])


class WholeValues(unittest.TestCase):
    ODD = "a\x0bb\x0cc\x1cd\x85RCONPort=5\u2028[X]\u2029e"

    def test_lines_end_only_where_ark_ends_them(self):
        self.assertEqual(whole_lines(f"A={self.ODD}\r\nB\rC\n\nD"), [f"A={self.ODD}\r\n", "B\r", "C\n", "\n", "D"])
        self.assertEqual(whole_lines(""), [])

    def test_a_removed_line_leaves_the_others_whole(self):
        text = f"[S]\nMotd={self.ODD}\nB=1\n"
        self.assertEqual(without_key(text, "s", "b"), f"[S]\nMotd={self.ODD}\n")
        self.assertEqual(section_values(text, "S"), {"Motd": self.ODD, "B": "1"})

    def test_the_players_own_ark_settings_keep_theirs(self):
        text = f"{ark_client_settings.SECTION}\nMotd={self.ODD}\n{ark_client_settings.KEY}=1\n"
        self.assertEqual(ark_client_settings.with_search_type(text, 3), text.replace("=1\n", "=3\n"))

    def test_the_servers_settings_file_keeps_its_values_too(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini"
            path.parent.mkdir(parents=True)
            text = "[ServerSettings]\nMotd=a\x85RCONPort=5\u2028[X]\nRCONPort=1\n"
            path.write_bytes(text.encode("utf-8"))
            edit_server_settings(Path(folder), {"RCONPort": None})
            self.assertEqual(path.read_bytes().decode("utf-8"), text.replace("RCONPort=1\n", ""))


if __name__ == "__main__":
    unittest.main()
