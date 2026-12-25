"""Mod Doctor's and the Modpack Builder's decisions without a window (mods_ai): labels, fixes and their
previews, today's allowance, the cleaned server log, the brief and the draft pack."""

import re
import unittest
from datetime import date, datetime, timezone

from sharever_connect import mods_ai
from sharever_connect.mods_api import (LABELS, LOG_MAX, DoctorResult, Finding, Fix, ModEntry, ModFacts, ModsError,
                                       Pack, Pick)

ETERNAL = ModEntry("893735676", "ARK Eternal")
PRIMAL = ModEntry("839162288", "Primal Fear")
S_PLUS = ModEntry("731604991", "Structures Plus (S+)")
SPY = ModEntry("1404697612", "Awesome Spyglass!")


def fact(mod_id, title=None, requires=(), found=True):
    return ModFacts(mod_id, title, found, True, False, None, tuple(requires))


class LabelTests(unittest.TestCase):
    def test_six_labels_each_with_its_own_word_and_icon(self):
        self.assertEqual(tuple(mods_ai.LOOK), LABELS)
        words = [look[0] for look in mods_ai.LOOK.values()]
        icons = [look[1] for look in mods_ai.LOOK.values()]
        self.assertEqual(len(set(words)), 6)
        self.assertEqual(len(set(icons)), 6, "never colour alone: every label has its own icon")
        self.assertEqual(mods_ai.LOOK["verified_issue"][2], "error")
        self.assertEqual(mods_ai.LOOK["no_known_issues"][2], "success")

    def test_every_fix_button_ends_in_an_ellipsis(self):
        for kind, (words, _icon) in mods_ai.FIX_BUTTON.items():
            self.assertTrue(words.endswith("…"), kind)

    def test_grouping_counts_findings_clean_and_unknown(self):
        result = DoctorResult("2026-12-21T12:00:00Z", "skipped", None, "verified_issue", None, (
            Finding("possible_issue", "ai", ("1404697612",), "Maybe", "", None, ()),
            Finding("verified_issue", "rules", ("839162288", "893735676"), "Needs another mod", "",
                    Fix("add", ("893735676",)), ())),
            (fact("839162288", "Primal Fear"), fact("731604991", "Structures Plus (S+)"),
             fact("1404697612")), None)
        groups = mods_ai.group(result, (PRIMAL, S_PLUS, SPY, ModEntry("99999", "")))
        self.assertEqual([item.label for item in groups.findings], ["verified_issue", "possible_issue"],
                         "worst first")
        self.assertEqual(groups.clean, ("731604991",))
        self.assertEqual(groups.unknown, ("99999",))
        self.assertEqual(groups.counts["verified_issue"], 1)
        self.assertEqual(groups.counts["no_known_issues"], 1)
        self.assertEqual(groups.counts["unknown"], 1)


class FixTests(unittest.TestCase):
    def test_remove_and_disable(self):
        mods = (PRIMAL, S_PLUS, SPY)
        self.assertEqual(mods_ai.apply_fix(mods, Fix("remove", ("731604991",))), (PRIMAL, SPY))
        after = mods_ai.apply_fix(mods, Fix("disable", ("1404697612",)))
        self.assertEqual([entry.enabled for entry in after], [True, True, False])
        self.assertEqual(after[2].label, "Awesome Spyglass!")

    def test_a_missing_mod_goes_above_the_mod_that_needs_it(self):
        facts = (fact("839162288", "Primal Fear", requires=("893735676",)), fact("893735676", "ARK Eternal"))
        after = mods_ai.apply_fix((S_PLUS, PRIMAL), Fix("add", ("893735676",)), facts)
        self.assertEqual([entry.id for entry in after], ["731604991", "893735676", "839162288"])
        self.assertEqual(after[1].label, "ARK Eternal")

    def test_adding_a_mod_that_is_there_but_off_turns_it_on(self):
        off = ModEntry(ETERNAL.id, ETERNAL.label, False)
        after = mods_ai.apply_fix((off, PRIMAL), Fix("add", (ETERNAL.id,)))
        self.assertEqual(after, (ETERNAL, PRIMAL))

    def test_reorder_is_exactly_the_order_sharever_app_sent(self):
        mods = (S_PLUS, SPY, PRIMAL, ETERNAL)
        order = ("893735676", "731604991", "839162288", "1404697612")
        after = mods_ai.apply_fix(mods, Fix("reorder", ("893735676", "839162288"), (), order))
        self.assertEqual(tuple(entry.id for entry in after), order)
        self.assertIsNone(mods_ai.apply_fix(mods, Fix("reorder", ("893735676", "839162288"))), "never its own order")

    def test_nothing_changes_is_none(self):
        self.assertIsNone(mods_ai.apply_fix((PRIMAL,), Fix("redownload", ("839162288",))))
        self.assertIsNone(mods_ai.apply_fix((PRIMAL,), Fix("none", ())))
        self.assertIsNone(mods_ai.apply_fix((PRIMAL,), Fix("remove", ("1111111",))))

    def test_every_plan_says_what_changes_and_when(self):
        mods = (S_PLUS, PRIMAL)
        for kind in ("add", "remove", "disable", "reorder"):
            ids = ("893735676",) if kind == "add" else ("839162288", "731604991") if kind == "reorder" else (
                "839162288",)
            plan = mods_ai.plan(Fix(kind, ids, (), ids if kind == "reorder" else ()), mods)
            keys = [key for key, _ in plan.rows]
            self.assertEqual(keys[0], "What changes", kind)
            self.assertIn("When", keys, kind)
            self.assertIsNotNone(plan.after, kind)
        self.assertTrue(mods_ai.plan(Fix("remove", ("839162288",)), mods).destructive)

    def test_the_order_plan_has_the_list_before_and_after(self):
        order = ("839162288", "731604991")
        plan = mods_ai.plan(Fix("reorder", order, (), order), (S_PLUS, PRIMAL))
        self.assertEqual(plan.before, (S_PLUS, PRIMAL))
        self.assertEqual(plan.after, (PRIMAL, S_PLUS))
        self.assertEqual(plan.rows[0][1], "Primal Fear moves from 2 to 1")

    def test_a_world_says_it_changes_only_once_saved(self):
        plan = mods_ai.plan(Fix("disable", ("839162288",)), (PRIMAL,), where="world")
        self.assertEqual(dict(plan.rows)["When"], mods_ai.WORLD_WHEN)

    def test_download_again_has_no_button_and_no_plan_that_claims_to_do_it(self):
        fix = Fix("redownload", ("839162288",))
        self.assertIsNone(mods_ai.fix_button(fix))
        plan = mods_ai.plan(fix, (PRIMAL,))
        self.assertIsNone(plan.after)
        self.assertEqual((plan.confirm, plan.rows), ("Close", (("What changes", "Nothing."),)))


class AllowanceTests(unittest.TestCase):
    def test_before_sharever_app_says_only_the_cost_is_shown(self):
        allowance = mods_ai.Allowance()
        self.assertEqual(allowance.line("ai", 0), "Uses 1 of today’s AI checks")
        self.assertFalse(allowance.spent("ai"))

    def test_what_the_server_said_and_when_more_come(self):
        allowance = mods_ai.Allowance()
        allowance.note("ai", 3)
        self.assertEqual(allowance.line("ai", 0), "3 AI checks left today")
        allowance.note("research", 1)
        self.assertEqual(allowance.line("research", 0), "1 source lookup left today")
        allowance.refused("build", ModsError("daily_limit", 429, retry_after=4 * 3600, limit=20), 1000)
        self.assertTrue(allowance.spent("build"))
        self.assertEqual(allowance.line("build", 1000), "No Builder messages left today · more in about 4 h")
        allowance.note("build", 5)
        self.assertEqual(allowance.line("build", 1000), "5 of 20 Builder messages left today")

    def test_a_new_day_forgets_yesterday(self):
        allowance = mods_ai.Allowance(day=date(2026, 12, 20))
        allowance.note("ai", 0, today=date(2026, 12, 20))
        self.assertTrue(allowance.spent("ai", today=date(2026, 12, 20)))
        self.assertFalse(allowance.spent("ai", today=date(2026, 12, 21)))


class LogTests(unittest.TestCase):
    LOG = ("[2026.12.21-21.40.12:000][  0]Commandline: Ragnarok?SessionName=Bence Ragnarok?ServerAdminPassword=hunter2\n"
           "[21:40:12] Mod 1999447172: file missing C:\\Users\\Bence\\ARK\\Mods\\1999447172.mod\n"
           "[21:40:13] Bence joined this ARK!\n"
           "[21:40:13] Connection from 203.0.113.9:7777 refused\n"
           "[21:40:14] Shutting down\n")

    def test_nothing_personal_leaves_the_pc(self):
        cleaned = mods_ai.clean_log(self.LOG, names=["KESTRELPC"])
        self.assertNotIn("hunter2", cleaned.text)
        self.assertNotIn("Bence", cleaned.text)
        self.assertNotIn("203.0.113.9", cleaned.text)
        self.assertNotIn("C:\\Users\\Bence", cleaned.text)   # 0.5.0: the path stays, the name never does
        self.assertIn("C:\\Users\\<user>\\ARK\\Mods\\1999447172.mod", cleaned.text)
        self.assertIn("file missing", cleaned.text)
        self.assertIn("Shutting down", cleaned.text)
        self.assertEqual(cleaned.dropped, 1)
        self.assertFalse(cleaned.cut)

    # A real-looking ARK server start: its command line (as ARK logs it) and lines with addresses and ids.
    ARK = ("[2026.12.21-21.40.11:512][  0]Log file open, 12/21/26 21:40:11\n"
           "[2026.12.21-21.40.11:513][  0]Commandline:  Ragnarok?listen?SessionName=Kovacs Family Ark?Port=7777?"
           "QueryPort=27015?ServerPassword=joinme42?ServerAdminPassword=Adm1n!pw?SpectatorPassword=spec_pw?"
           "RCONEnabled=True?RCONPort=27020?MaxPlayers=10 -server -log -NoBattlEye\n"
           "[2026.12.21-21.40.12:000][  0]RCONPassword=rc0n-secret\n"
           "[2026.12.21-21.40.12:100][  0]Loading mod C:\\Users\\Kovacs Peter\\AppData\\Local\\Sharever\\server\\"
           "ShooterGame\\Content\\Mods\\731604991.mod\n"
           "[2026.12.21-21.40.13:200][  0]Server bound to 192.168.1.23:7777 and [2a02:ab88:1234:5600::1f]:7777\n"
           "[2026.12.21-21.40.13:300][  0]Steam owner 76561198012345678 validated\n"
           "[2026.12.21-21.40.13:400][  0]Primal Fear: missing dependency 1999447172\n")

    def test_an_ark_log_and_its_command_line_keep_no_secrets(self):
        cleaned = mods_ai.clean_log(self.ARK, names=["KESTRELPC"]).text
        for secret in ("joinme42", "Adm1n!pw", "spec_pw", "rc0n-secret", "Kovacs", "192.168.1.23",
                       "2a02:ab88", "76561198012345678"):
            self.assertNotIn(secret, cleaned)
        self.assertIn("C:\\Users\\<user>\\AppData\\Local\\Sharever\\server\\ShooterGame\\Content\\Mods\\731604991.mod",
                      cleaned)
        self.assertIn("missing dependency 1999447172", cleaned, "mod ids and the problem stay")
        self.assertIn("?Port=7777?", cleaned)
        self.assertIn("RCONPort=27020", cleaned)
        self.assertEqual(mods_ai.redact_log_text(cleaned, names=[]), cleaned, "running it again changes nothing")

    def test_each_kind_of_secret_on_its_own(self):
        line = mods_ai.redact_log_line
        self.assertEqual(line("x?ServerAdminPassword=abc?y=1", []), "x?ServerAdminPassword=<removed>?y=1")
        self.assertEqual(line("ServerPassword = \"a b\"", []), "ServerPassword = <removed>")
        self.assertEqual(line("rcon_password: abc", []), "rcon_password: <removed>")
        self.assertEqual(line("D:\\Users\\bob\\x.mod", []), "D:\\Users\\<user>\\x.mod")
        self.assertEqual(line("from 10.0.0.255:27015", []), "from <address>")
        self.assertEqual(line("from fe80::1", []), "from <address>")
        self.assertEqual(line("id 76561190000000001.", []), "id <steam id>.")
        self.assertEqual(line("on KESTRELPC now", ["KESTRELPC"]), "on <pc> now")
        for kept in ("Mod 731604991 loaded", "[21:40:12] UObject::Load ok", "Version 358.24"):
            self.assertEqual(line(kept, []), kept)

    def test_the_doctor_call_redacts_again_whatever_it_is_given(self):
        sent = []

        def post(path, body, limit=None):
            sent.append(body)
            return {"ai": "skipped", "label": "no_known_issues", "checkedAt": "2026-12-21T21:40:00Z", "findings": []}

        from sharever_connect.mods_api import ModEntry, ModsApi
        ModsApi(post).doctor([ModEntry("731604991", "S+")], ai=False, log="ServerAdminPassword=hunter2 from 1.2.3.4")
        self.assertNotIn("hunter2", sent[0]["log"])
        self.assertNotIn("1.2.3.4", sent[0]["log"])

    def test_a_long_log_keeps_its_end_under_the_limit(self):
        text = "\n".join(f"[21:{i // 60:02d}:{i % 60:02d}] line {i} loading something" for i in range(2000))
        cleaned = mods_ai.clean_log(text, names=[])
        self.assertLessEqual(len(cleaned.text.encode("utf-8")), LOG_MAX)
        self.assertTrue(cleaned.cut)
        self.assertTrue(cleaned.text.endswith("line 1999 loading something"))


class BriefAndPackTests(unittest.TestCase):
    def test_the_brief_keeps_only_what_the_contract_takes(self):
        doc = mods_ai.brief(style="hardcore", map_id="Ragnarok", players=3, wants=" harder dinos ", avoid="",
                            max_mods=40, must_have=("731604991", "nope"))
        self.assertEqual(doc, {"mapId": "Ragnarok", "players": 3, "style": "hardcore", "wants": "harder dinos",
                               "mustHave": ["731604991"]})
        self.assertEqual(mods_ai.brief_words(doc, {"Ragnarok": "Ragnarok"}), "Ragnarok · 3 players · Hardcore")
        self.assertEqual(mods_ai.brief(map_id="../x", players=0, style="wild"), {})

    def test_the_draft_is_core_then_the_optional_mods_switched_on(self):
        pack = Pack("Pack", (Pick("839162288", "Primal Fear", "", 3 * 1024 ** 3, ()),),
                    (Pick("731604991", "S+", "", 890 * 1024 ** 2, ()), Pick("1404697612", "Spy", "", None, ())))
        self.assertEqual([entry.id for entry in mods_ai.pack_entries(pack)], ["839162288"])
        on = {"731604991"}
        self.assertEqual([entry.id for entry in mods_ai.pack_entries(pack, on)], ["839162288", "731604991"])
        self.assertEqual(mods_ai.pack_line(pack, on), "2 mods · 3.9 GB")
        self.assertEqual(mods_ai.pack_line(pack, {"1404697612"}), "2 mods · 3.0 GB and more")

    def test_time_words(self):
        now = datetime(2026, 12, 21, 12, 30, tzinfo=timezone.utc)
        self.assertEqual(mods_ai.ago("2026-12-21T12:29:30Z", now), "just now")
        self.assertEqual(mods_ai.ago("2026-12-21T12:18:00Z", now), "12 minutes ago")
        self.assertEqual(mods_ai.ago("2026-12-21T09:30:00Z", now), "3 h ago")
        self.assertEqual(mods_ai.ago("nonsense", now), "")

    def test_no_words_use_we(self):
        texts = [mods_ai.LIST_WHEN, mods_ai.WORLD_WHEN, *[w for w, _ in mods_ai.FIX_BUTTON.values()],
                 *[look[0] for look in mods_ai.LOOK.values()]]
        for text in texts:
            self.assertIsNone(re.search(r"\b(we|our|us|I|me)\b", text), text)



class SteamCheckTests(unittest.TestCase):
    """AI-suggested ids join a list only once mods/lookup confirms them as ARK mods (fake Steam, no network)."""

    def api(self, **setup):
        from sharever_connect.mods_api import ModsApi
        from tests.fake_mods_server import FakeModsServer
        server = FakeModsServer()
        for key, value in setup.items():
            setattr(server, key, value)
        return server, ModsApi(server.post)

    def test_steam_titles_for_ark_mods_and_nothing_for_the_rest(self):
        server, api = self.api()
        steam = mods_ai.check_on_steam(api, ["893735676", "55555", "1111111111", "2222222222", "x"])
        self.assertTrue(steam.checked)
        self.assertEqual(steam.titles, {"893735676": "ARK Eternal"}, "unknown, not for ARK and banned are left out")
        self.assertEqual(server.calls[-1], ("mods/lookup", {"gameId": "ark_se",
                                                            "ids": ["893735676", "55555", "1111111111", "2222222222"]}))

    def test_no_lookup_route_or_offline_is_never_a_yes(self):
        for setup in ({"lookup_live": False}, {"offline": True}):
            _server, api = self.api(**setup)
            steam = mods_ai.check_on_steam(api, ["893735676"])
            self.assertFalse(steam.checked, setup)
            self.assertFalse(steam.confirmed("893735676"), setup)

    def test_an_add_fix_adds_only_what_steam_confirmed_under_steams_title(self):
        fix = Fix("add", ("893735676", "55555"))
        steam = mods_ai.SteamCheck({"893735676": "ARK Eternal (Steam)"})
        after = mods_ai.apply_fix((PRIMAL,), fix, (), steam)
        self.assertEqual([(e.id, e.label) for e in after], [("839162288", "Primal Fear"),
                                                             ("893735676", "ARK Eternal (Steam)")])
        plan = mods_ai.plan(fix, (PRIMAL,), steam=steam)
        self.assertIsNone(plan.after)
        self.assertEqual(plan.blocked, "Steam doesn’t know Workshop mod 55555 as an ARK mod, so it can’t be added.")
        good = mods_ai.plan(Fix("add", ("893735676",)), (PRIMAL,), steam=steam)
        self.assertEqual(good.blocked, "")
        self.assertIn("ARK Eternal (Steam) is added", good.rows[0][1], "Steam's title, not the raw id")
        unchecked = mods_ai.plan(Fix("add", ("893735676",)), (PRIMAL,), steam=mods_ai.SteamCheck({}, False))
        self.assertEqual((unchecked.after, unchecked.blocked), (None, mods_ai.NOT_CHECKED))

    def test_a_pack_keeps_only_picks_steam_confirmed(self):
        pack = Pack("Pack", (Pick("839162288", "AI title", "", None, ()), Pick("55555", "Made up", "", None, ())), ())
        steam = mods_ai.SteamCheck({"839162288": "Primal Fear"})
        self.assertEqual([(e.id, e.label) for e in mods_ai.pack_entries(pack, (), steam)],
                         [("839162288", "Primal Fear")])
        self.assertEqual(mods_ai.pack_entries(pack, (), mods_ai.SteamCheck({}, False)), ())

    def test_no_words_use_we(self):
        for text in (mods_ai.NOT_CHECKED, mods_ai.NOT_ON_STEAM):
            self.assertIsNone(re.search(r"\b(we|our|us|I|me)\b", text), text)

if __name__ == "__main__":
    unittest.main()
