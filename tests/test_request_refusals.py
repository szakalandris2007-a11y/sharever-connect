"""A refused request says what was refused (build22 said "sharever.app didn't accept that… (invalid_request)").

- Connect's own check before sending: the log names the JSON path and the schema keyword, never a value, and the
  words name the setting by its catalog label.
- sharever.app's 400 {error: "invalid_request", field, reason, keys?}: read tolerantly, turned into plain words.
  A site without those fields keeps today's line.
- Connect's request rules for worlds/create, worlds/update and worlds/privacy are the site's: every sample here
  is judged the same by Connect's check and by the site's own rules (tests/fake_parity_server.py).
"""

import json
import unittest
import urllib.error
import urllib.request

from sharever_connect import parity, social
from sharever_connect.mods_api import ModsError
from sharever_connect.social import NO_URLS, SECRETS_STAY, SocialClient, SocialError, message, refusal_words
from sharever_connect.social_qt import PARITY_ERRORS
from tests.fake_parity_server import FakeParityServer

CREW = "7a2d4f9e-0000-4000-8000-000000000002"
OTHER_CREW = "7a2d4f9e-0000-4000-8000-000000000003"
SECRET_VALUE = "hunter2-" * 80   # over 500 characters: a value that must never reach a log or a message
CREATE = {"name": "Rex", "mapId": "TheIsland", "privacy": "invite"}
MOD = {"id": "731604991", "label": "Structures Plus", "enabled": True}


def linked(**options):
    server = FakeParityServer(crews={CREW: "Night Raiders"}, **options)
    return SocialClient("https://sharever.app", lambda: "device-token", server), server


def site_takes(server, path, body):
    request = urllib.request.Request(f"https://sharever.app/api/public/connect/v1/{path}",
                                     data=json.dumps(body).encode(), method="POST")
    try:
        server(request)
        return True
    except urllib.error.HTTPError as error:
        return error.code != 400


def refused(answer, status=400):
    return SocialError(answer.get("error"), status, answer=answer)


class LocalCheckTests(unittest.TestCase):
    def test_indexed_catalog_keys_are_sent(self):
        client, server = linked()
        settings = {"PerLevelStatsMultiplier_Player[7]": 3.0, "PerLevelStatsMultiplier_DinoTamed[7]": 2.0}
        reply = client.parity("worlds/create", {**CREATE, "settings": settings})
        self.assertEqual(server.worlds[reply["worldId"]]["settings"], settings)
        client.parity("worlds/update", {"worldId": reply["worldId"], "expectedRevision": 1,
                                        "settings": {"PerLevelStatsMultiplier_Player[7]": 4.0}})
        self.assertEqual(server.worlds[reply["worldId"]]["settings"]["PerLevelStatsMultiplier_Player[7]"], 4.0)

    def test_a_refused_setting_is_named_and_logged_without_its_value(self):
        client, server = linked()
        body = {**CREATE, "settings": {"PerLevelStatsMultiplier_Player[7]": SECRET_VALUE}}
        with self.assertLogs("sharever_connect.social", "INFO") as logs, self.assertRaises(SocialError) as caught:
            client._post("worlds/create", body)
        error = caught.exception
        self.assertEqual((error.code, error.local, error.field, error.why), ("invalid_request", True, "settings",
                                                                             "maxLength"))
        self.assertEqual(server.requests, [], "nothing left the PC")
        self.assertEqual(message(error, "create this world", PARITY_ERRORS),
                         "Connect couldn’t send the setting ‘Player level-up: Weight’. Remove it or change it.")
        text = "\n".join(logs.output)
        self.assertIn("worlds/create not sent: settings fails maxLength (PerLevelStatsMultiplier_Player[7])", text)
        self.assertNotIn("hunter2", text)

    def test_a_setting_the_catalog_refuses_is_named(self):
        client, server = linked()
        with self.assertLogs("sharever_connect.social", "INFO") as logs, self.assertRaises(SocialError) as caught:
            client.parity("worlds/create", {**CREATE, "settings": {"TamingSpeedMultiplier": "fast-" + SECRET_VALUE,
                                                                   "NotASetting": 1}})
        self.assertEqual(server.requests, [])
        words = message(caught.exception, "create this world", PARITY_ERRORS)
        self.assertEqual(words, "Connect couldn’t send the settings ‘NotASetting’, ‘Taming speed’. "
                                "Remove them or change them.")
        self.assertNotIn("hunter2", "\n".join(logs.output) + words)

    def test_a_mod_without_a_name_is_named_by_its_place(self):
        problem = social.request_problem(social._REQUESTS["worlds/update"], {
            "worldId": "6f1c3f8e-0000-4000-8000-000000000001", "expectedRevision": 3,
            "mods": [MOD, {"id": "889745138", "enabled": True}]})
        self.assertEqual(problem, ("mods.1.label", "required", ()))
        self.assertEqual(message(SocialError("invalid_request", refused=problem)),
                         "Connect couldn’t send the mod list: mod 2 has no name.")

    def test_a_mod_twice_and_a_crew_out_of_place(self):
        client, server = linked()
        with self.assertRaises(SocialError) as caught:
            client.parity("worlds/create", {**CREATE, "mods": [MOD, dict(MOD)]})
        self.assertEqual(message(caught.exception), "Connect couldn’t send the mod list: mod 2 is in it twice.")
        with self.assertRaises(SocialError) as caught:
            client.parity("worlds/create", {**CREATE, "crewId": CREW})
        self.assertEqual((caught.exception.field, caught.exception.local), ("crewId", True))
        self.assertIn("Connect couldn’t send that crew", message(caught.exception))
        self.assertEqual(server.requests, [])

    def test_a_local_refusal_never_says_the_general_line(self):
        for body in ({**CREATE, "later": 1}, {"name": "Rex"}, {**CREATE, "hostThisDevice": "yes"}):
            problem = social.request_problem(social._REQUESTS["worlds/create"], body)
            words = message(SocialError("invalid_request", refused=problem), "create this world", PARITY_ERRORS)
            with self.subTest(problem=problem):
                self.assertTrue(words.startswith("Connect couldn’t send"), words)
                self.assertNotEqual(words, PARITY_ERRORS["invalid_request"])

    def test_every_mod_goes_with_a_label(self):
        client, server = linked()
        reply = client.parity("worlds/create", {**CREATE, "mods": [{"id": "889745138", "enabled": True}, MOD]})
        self.assertEqual(server.worlds[reply["worldId"]]["mods"][0],
                         {"id": "889745138", "label": "Workshop mod 889745138", "enabled": True})
        self.assertEqual(parity.mod_entry("889745138", "  Awesome   SpyGlass! "),
                         {"id": "889745138", "label": "Awesome SpyGlass!", "enabled": True})
        self.assertEqual(parity.mod_title("889745138", "Workshop mod 889745138"), "")
        self.assertEqual(parity.mod_title("889745138", "Awesome SpyGlass!"), "Awesome SpyGlass!")
        from types import SimpleNamespace
        from sharever_connect.ark_profiles import Profile, outgoing
        from sharever_connect.mods_follow import world_mods
        entries = [SimpleNamespace(id="889745138", label="", enabled=True)]
        check = social._REQUESTS["worlds/update"]
        for mods in (world_mods(SimpleNamespace(mods=entries)),
                     outgoing(Profile(mods=(("889745138", "", True),)), True)[1]):
            self.assertTrue(check.is_valid({"worldId": "6f1c3f8e-0000-4000-8000-000000000001",
                                            "expectedRevision": 1, "mods": mods}), mods)


class ServerAnswerTests(unittest.TestCase):
    def test_the_sites_refusals_in_plain_words(self):
        cases = (
            ({"field": "settings", "reason": "unknown_or_out_of_range", "keys": ["TamingSpeedMultiplier"]},
             "Sharever didn’t accept the setting ‘Taming speed’. Remove it or change it."),
            ({"field": "settings", "reason": "unknown_or_out_of_range",
              "keys": ["TamingSpeedMultiplier", "PerLevelStatsMultiplier_Player[7]"]},
             "Sharever didn’t accept the settings ‘Taming speed’, ‘Player level-up: Weight’. "
             "Remove them or change them."),
            ({"field": "mods.3.label", "reason": "invalid_type"},
             "Sharever didn’t accept the mod list: mod 4 has no name."),
            ({"field": "mods", "reason": "too_big"}, "Sharever didn’t accept the mod list: it has more than 200 mods."),
            ({"field": "settings", "reason": "forbidden_key", "keys": ["ServerAdminPassword"]},
             "Passwords and RCON settings stay on this PC: ServerAdminPassword."),
            ({"field": "iniOverrides", "reason": "forbidden_key",
              "keys": ["RCONPort=27020", "<b>RCONEnabled</b>\n", "RCONPort", "A", "B" * 100]},
             "Passwords and RCON settings stay on this PC: RCONPort, bRCONEnabled/b, A and 1 more."),
            ({"field": "iniOverrides", "reason": "forbidden_key", "keys": [7, None, "\u202e", "<>"]}, SECRETS_STAY),
            ({"field": "gameIniOverrides", "reason": "remote_url", "keys": ["+BanListURL"]},
             "Settings ending in URL can’t be saved on Sharever: +BanListURL."),
            ({"field": "iniOverrides", "reason": "remote_url", "keys": ["Message"]},
             "Settings with a web address can’t be saved on Sharever: Message."),
            ({"field": "iniOverrides", "reason": "forbidden_key"}, SECRETS_STAY),
            ({"field": "gameIniOverrides", "reason": "remote_url"}, NO_URLS),
            ({"field": "gameIniOverrides", "reason": "too_large"},
             "The extra Game.ini lines are too long to keep on Sharever."),
            ({"field": "mapId", "reason": "unknown_map"}, "Sharever doesn’t know that map. Pick another map."),
            ({"field": "launch", "reason": "invalid_launch"},
             "Sharever didn’t accept the launch options. Check them and try again."),
            ({"field": "preset", "reason": "unknown_preset"},
             "Sharever didn’t accept that play style. Pick another one."),
            ({"field": "config", "reason": "invalid_config"},
             "Sharever didn’t accept this world’s settings. Check them and try again."),
        )
        for answer, words in cases:
            with self.subTest(answer=answer):
                error = refused({"error": "invalid_request", **answer})
                self.assertEqual(message(error, "create this world", PARITY_ERRORS), words)
        self.assertEqual(SECRETS_STAY, "Passwords and RCON settings stay on this PC.")
        self.assertEqual(NO_URLS, "Settings ending in URL can’t be saved on Sharever.")

    def test_a_site_without_the_fields_keeps_todays_line(self):
        for answer in ({"error": "invalid_request"}, {"error": "invalid_request", "field": None, "reason": 7},
                       {"error": "invalid_request", "field": "somethingNew", "reason": "odd"}):
            self.assertEqual(message(refused(answer), "create this world", PARITY_ERRORS),
                             PARITY_ERRORS["invalid_request"])
        self.assertIsNone(refusal_words(refused({"error": "conflict", "field": "settings"}, 409)))

    def test_odd_answers_are_read_safely(self):
        hostile = {"error": "invalid_request", "field": "settings",
                   "keys": ["<b>Taming</b>\nSpeed\u202e", 7, None, "k" * 161, {"a": 1}] + ["Key%d" % n for n in range(300)]}
        error = refused(hostile)
        self.assertLessEqual(len(error.keys), 20)
        self.assertTrue(all(isinstance(key, str) and len(key) <= 160 and "\n" not in key and "\u202e" not in key
                            for key in error.keys))
        words = message(error)
        self.assertLess(len(words), 400)
        self.assertIn("and 13 more", words)   # 16 readable names of the first 20
        for answer in ({"field": "x" * 500}, {"field": "mods.3.label\n<img>"}, {"field": ["settings"]},
                       {"field": "settings", "keys": "TamingSpeedMultiplier"}, {"reason": "A" * 99},
                       {"field": "mods.99999999999999999999.label"}, {"field": "settings", "keys": {"a": 1}}):
            with self.subTest(answer=answer):
                words = message(refused({"error": "invalid_request", **answer}), "", PARITY_ERRORS)
                self.assertIsInstance(words, str)
                self.assertNotIn("<img>", words)

    def test_the_real_path_logs_names_only(self):
        client, server = linked()
        body = {**CREATE, "settings": {"TamingSpeedMultiplier": 5.0}, "iniOverrides": "[ServerSettings]\nBanListURL=x\n"}
        with self.assertLogs("sharever_connect.social", "INFO") as logs, self.assertRaises(SocialError) as caught:
            client.parity("worlds/create", body)
        self.assertEqual((caught.exception.field, caught.exception.why, caught.exception.local),
                         ("iniOverrides", "remote_url", False))
        self.assertEqual(message(caught.exception, "", PARITY_ERRORS),
                         "Settings ending in URL can’t be saved on Sharever: BanListURL.")
        self.assertIn("worlds/create refused: field iniOverrides, reason remote_url, keys 1", "\n".join(logs.output))
        self.assertNotIn("BanListURL", "\n".join(logs.output))
        old, _server = linked(detail=False)
        with self.assertRaises(SocialError) as caught:
            old.parity("worlds/create", body)
        self.assertEqual(message(caught.exception, "", PARITY_ERRORS), PARITY_ERRORS["invalid_request"])

    def test_a_shared_profile_names_the_setting_too(self):
        from sharever_connect.views.mods_parts import refusal_words as shared_words
        error = ModsError.from_answer(400, {"error": "invalid_request", "field": "settings",
                                            "reason": "unknown_or_out_of_range", "keys": ["TamingSpeedMultiplier"]})
        self.assertEqual(shared_words(error),
                         "Sharever didn’t accept the setting ‘Taming speed’. Remove it or change it.")
        error = ModsError.from_answer(400, {"error": "invalid_request", "field": "mods.3.label", "reason": "invalid_type"})
        self.assertEqual(shared_words(error), "Sharever didn’t accept the mod list: mod 4 has no name.")
        self.assertEqual(ModsError.from_answer(400, {"error": "invalid_request", "keys": "x"}).keys, ())


class AlignedRulesTests(unittest.TestCase):
    """Connect's check and the site's rules give the same verdict on each body: stricter here and a good world is
    never sent (build22), looser and the site's 400 comes back instead of plain words before sending."""

    def setUp(self):
        self.server = FakeParityServer(crews={CREW: "Night Raiders"})
        client = SocialClient("https://sharever.app", lambda: "device-token", self.server)
        self.world = client.parity("worlds/create", dict(CREATE))["worldId"]
        self.server.worlds[self.world]["revision"] = 3

    def verdicts(self, path, body):
        self.server.worlds[self.world]["revision"] = 3
        return social._REQUESTS[path].is_valid(body), site_takes(self.server, path, body)

    def test_create_update_and_privacy_bodies(self):
        update = {"worldId": self.world, "expectedRevision": 3}
        privacy = {"worldId": self.world}
        samples = [
            # worlds/create
            ("worlds/create", CREATE, True),
            ("worlds/create", {**CREATE, "privacy": "private", "preset": "relaxed", "hostThisDevice": True}, True),
            ("worlds/create", {**CREATE, "privacy": "crew", "crewId": CREW}, True),
            ("worlds/create", {**CREATE, "privacy": "crew"}, False),                       # a crew world names it
            ("worlds/create", {**CREATE, "crewId": CREW}, False),                          # and only a crew world
            ("worlds/create", {**CREATE, "privacy": "crew", "crewId": "c1"}, False),       # a crew id is a UUID
            ("worlds/create", {**CREATE, "privacy": "public"}, False),
            ("worlds/create", {**CREATE, "name": ""}, False),
            ("worlds/create", {**CREATE, "name": "x" * 60}, True),
            ("worlds/create", {**CREATE, "name": "x" * 61}, False),
            ("worlds/create", {**CREATE, "mapId": "x" * 65}, False),
            ("worlds/create", {**CREATE, "preset": "pvp1000"}, False),
            ("worlds/create", {**CREATE, "contract": 2}, False),
            ("worlds/create", {**CREATE, "launch": {"branch": "public"}}, False),          # launch is worlds/update's
            ("worlds/create", {**CREATE, "settings": {"PerLevelStatsMultiplier_Player[7]": 3.0}}, True),
            ("worlds/create", {**CREATE, "settings": {"PerLevelStatsMultiplier_DinoTamed_Add[11]": 0.5}}, True),
            ("worlds/create", {**CREATE, "settings": {"serverPVE": True, "MaxPlayers": 20, "XPMultiplier": 1.5}}, True),
            ("worlds/create", {**CREATE, "settings": {"MaxPlayers": None}}, False),
            ("worlds/create", {**CREATE, "settings": {"MaxPlayers": [20]}}, False),
            ("worlds/create", {**CREATE, "settings": {"k" * 161: 1}}, False),
            ("worlds/create", {**CREATE, "settings": {"": 1}}, False),
            ("worlds/create", {**CREATE, "settings": {"ServerCrosshair": "x" * 501}}, False),
            ("worlds/create", {**CREATE, "mods": [MOD]}, True),
            ("worlds/create", {**CREATE, "mods": [{**MOD, "label": ""}]}, True),
            ("worlds/create", {**CREATE, "mods": [{**MOD, "label": "x" * 80}]}, True),
            ("worlds/create", {**CREATE, "mods": [{**MOD, "label": "x" * 81}]}, False),
            ("worlds/create", {**CREATE, "mods": [{"id": MOD["id"], "enabled": True}]}, False),   # label required
            ("worlds/create", {**CREATE, "mods": [{**MOD, "id": "1234"}]}, False),
            ("worlds/create", {**CREATE, "mods": [{**MOD, "title": "x"}]}, False),
            ("worlds/create", {**CREATE, "mods": [{**MOD, "id": str(100000 + n)} for n in range(200)]}, True),
            ("worlds/create", {**CREATE, "mods": [{**MOD, "id": str(100000 + n)} for n in range(201)]}, False),
            ("worlds/create", {**CREATE, "iniOverrides": "x" * 200000}, True),
            ("worlds/create", {**CREATE, "gameIniOverrides": "x" * 200001}, False),
            # worlds/update
            ("worlds/update", update, True),
            ("worlds/update", {"worldId": self.world}, False),
            ("worlds/update", {"worldId": self.world, "expectedRevision": 0}, False),      # a revision is 1 or more
            ("worlds/update", {**update, "name": "New name", "mapId": "Ragnarok"}, True),
            ("worlds/update", {**update, "settings": {"PerLevelStatsMultiplier_Player[7]": 3.0}}, True),
            ("worlds/update", {**update, "mods": [MOD]}, True),
            ("worlds/update", {**update, "mods": [{"id": MOD["id"], "enabled": True}]}, False),
            ("worlds/update", {**update, "launch": {"branch": "public", "flags": ["x" * 80] * 32}}, True),
            ("worlds/update", {**update, "launch": {"branch": "public", "flags": ["x" * 81]}}, False),
            ("worlds/update", {**update, "launch": {"branch": "public", "flags": ["x"] * 33}}, False),
            ("worlds/update", {**update, "launch": {"branch": "beta"}}, False),
            ("worlds/update", {**update, "privacy": "private"}, False),                    # worlds/privacy's
            ("worlds/update", {**update, "hostThisDevice": True}, False),
            # worlds/privacy
            ("worlds/privacy", {**privacy, "privacy": "private"}, True),
            ("worlds/privacy", {**privacy, "privacy": "invite"}, True),
            ("worlds/privacy", {**privacy, "privacy": "crew", "crewId": CREW}, True),
            ("worlds/privacy", {**privacy, "privacy": "crew"}, False),
            ("worlds/privacy", {**privacy, "privacy": "invite", "crewId": CREW}, False),
            ("worlds/privacy", {**privacy, "privacy": "crew", "crewId": "c1"}, False),
            ("worlds/privacy", {**privacy, "privacy": "friends"}, False),
            ("worlds/privacy", privacy, False),
            ("worlds/privacy", {**privacy, "privacy": "private", "name": "x"}, False),
        ]
        for path, body, good in samples:
            with self.subTest(path=path, body=str(body)[:120]):
                self.assertEqual(self.verdicts(path, body), (good, good))

    def test_the_rules_as_numbers(self):
        create, update = (parity.V28[path][0]["properties"] for path in ("worlds/create", "worlds/update"))
        self.assertEqual(parity.SETTINGS["propertyNames"], {"minLength": 1, "maxLength": 160})
        self.assertEqual(parity.SETTING_VALUE, {"type": ["boolean", "integer", "number", "string"], "maxLength": 500})
        self.assertEqual(parity.MOD["required"], ["id", "label", "enabled"])
        self.assertEqual((parity.MODS["maxItems"], parity.MOD["properties"]["label"]["maxLength"]), (200, 80))
        self.assertEqual(parity.LAUNCH["properties"]["flags"], {"type": "array", "maxItems": 32,
                                                                "items": {"type": "string", "maxLength": 80}})
        self.assertEqual(create["mapId"], {"type": "string", "minLength": 1, "maxLength": 64})
        self.assertEqual(create["name"], {"type": "string", "minLength": 1, "maxLength": 60})
        self.assertEqual(update["expectedRevision"]["exclusiveMinimum"], 0)
        self.assertEqual(create["iniOverrides"]["maxLength"], 200000)
        self.assertEqual(parity.V28["worlds/delete"][0]["properties"]["confirmName"]["maxLength"], 60)
        self.assertIn("launch", update)
        self.assertNotIn("launch", create)

    def test_a_reply_is_read_more_loosely_than_a_request_is_sent(self):
        """An older world on the site (a mod without a label, a long value) still opens."""
        from jsonschema import Draft202012Validator
        world = {"worldId": self.world, "name": "Old", "revision": 1, "canEdit": True,
                 "settings": {"PerLevelStatsMultiplier_Player[7]": 3.0, "ServerCrosshair": "x" * 600},
                 "mods": [{"id": "731604991", "enabled": True}]}
        self.assertTrue(Draft202012Validator(parity.V28["worlds/get"][1]).is_valid(world))

    def test_a_broadcast_is_one_printable_line_without_a_bar(self):
        check = social._REQUESTS["worlds/admin"]
        body = {"worldId": self.world, "action": "broadcast", "idempotencyKey": "k" * 32}
        self.assertTrue(check.is_valid({**body, "message": "Restart in 5 minutes"}))
        for text in ("a|b", "a\nb", "a\tb", ""):
            self.assertFalse(check.is_valid({**body, "message": text}), text)
        problem = social.request_problem(check, {**body, "message": "a|b"})
        self.assertEqual(message(SocialError("invalid_request", refused=problem)),
                         "Connect couldn’t send that message. Keep it to one line, without the | character.")


class CreateWorldWordsTests(unittest.TestCase):
    """New world: a refusal that names what was refused shows those words alone; the general line keeps its code."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def problem_after(self, reply):
        from tests.test_create_world import FakeSocial, Harness, discard
        harness = Harness(FakeSocial(replies={"worlds/create": reply}))
        self.addCleanup(discard, harness.view)
        harness.view.name_field.setText("Island Crew")
        harness.view.show_part("who")
        harness.view.go_on()
        self.assertFalse(harness.view.creating)
        return harness.view.problem.text()

    def test_a_named_refusal_and_the_general_one(self):
        error = SocialError("invalid_request", refused=("settings", "maxLength", ("TamingSpeedMultiplier",)))
        words = message(error, "create this world", PARITY_ERRORS)
        self.assertEqual(self.problem_after((None, words, "invalid_request")),
                         "Connect couldn’t send the setting ‘Taming speed’. Remove it or change it.")
        general = PARITY_ERRORS["invalid_request"]
        self.assertEqual(self.problem_after((None, general, "invalid_request")), f"{general} (invalid_request)")


if __name__ == "__main__":
    unittest.main()
