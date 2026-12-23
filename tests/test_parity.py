"""Contract 2.8 (appParity): every endpoint's request and reply schema, and the client's checks."""

import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from sharever_connect.parity import V28
from sharever_connect.social import SocialError
from tests.test_social import client

ROOT = Path(__file__).resolve().parents[1]
WORLD = "6f1c3f8e-0000-4000-8000-000000000001"
KEY = "k" * 32
STEAM = "76561198000000001"
CREW = "7a2d4f9e-0000-4000-8000-000000000002"   # a crew's id is a UUID, as on the site
SUMMARY = {"worldId": WORLD, "name": "Crew Island", "game": "ark_se", "mapId": "TheIsland", "status": "running",
           "statusLabel": "Running", "role": "owner", "privacy": "crew", "crewId": "c1", "crewName": "Raiders",
           "hostDeviceId": "d1", "hostIsThisDevice": False, "hostName": "Anna", "revision": 3, "pve": True,
           "modsCount": 2, "passwordProtected": False, "updatedAt": "2026-12-08T00:00:00+00:00"}
EDITABLE = {"worldId": WORLD, "name": "Crew Island", "game": "ark_se", "mapId": "TheIsland", "privacy": "crew",
            "crewId": "c1", "revision": 3, "preset": "custom", "settings": {"MaxPlayers": 10, "serverPVE": True},
            "mods": [{"id": "731604991", "label": "Structures Plus", "enabled": True}],
            "launch": {"branch": "public", "flags": []}, "role": "owner", "canEdit": True, "catalogVersion": "1",
            "iniOverrides": "", "gameIniOverrides": None}

# path -> (a valid request, a valid reply, requests the site would refuse)
CASES = {
    "worlds/list": ({}, {"worlds": [SUMMARY]}, [{"x": 1}]),
    "worlds/get": ({"worldId": WORLD}, EDITABLE, [{}, {"worldId": "nope"}]),
    "worlds/create": ({"name": "New", "mapId": "TheIsland", "privacy": "private", "preset": "relaxed",
                       "hostThisDevice": True}, {"worldId": WORLD, "revision": 1},
                      [{"name": "", "mapId": "TheIsland", "privacy": "private"},
                       {"name": "New", "mapId": "TheIsland", "privacy": "public"},
                       {"name": "New", "mapId": "TheIsland", "privacy": "private", "contract": 2}]),
    "worlds/update": ({"worldId": WORLD, "expectedRevision": 3, "settings": {"MaxPlayers": 12},
                       "mods": [{"id": "731604991", "label": "Structures Plus", "enabled": False}]}, {"revision": 4},
                      [{"worldId": WORLD}, {"worldId": WORLD, "expectedRevision": 3, "mods": [{"id": "12", "enabled": True}]},
                       # the site's ParityMods: a mod without a label is refused, and so is revision 0
                       {"worldId": WORLD, "expectedRevision": 3, "mods": [{"id": "731604991", "enabled": True}]},
                       {"worldId": WORLD, "expectedRevision": 0}]),
    "worlds/privacy": ({"worldId": WORLD, "privacy": "crew", "crewId": CREW}, {"ok": True},
                       [{"worldId": WORLD}, {"worldId": WORLD, "privacy": "crew"},
                        {"worldId": WORLD, "privacy": "crew", "crewId": "c1"},
                        {"worldId": WORLD, "privacy": "invite", "crewId": CREW}]),
    "worlds/delete": ({"worldId": WORLD, "confirmName": "Crew Island"}, {"ok": True}, [{"worldId": WORLD}]),
    "worlds/member-role": ({"worldId": WORLD, "userId": "u1", "role": "admin"}, {"ok": True},
                           [{"worldId": WORLD, "userId": "u1", "role": "owner"}]),
    "worlds/member-remove": ({"worldId": WORLD, "userId": "u1"}, {"ok": True}, [{"worldId": WORLD}]),
    "worlds/leave": ({"worldId": WORLD}, {"ok": True}, [{}]),
    "worlds/backup": ({"worldId": WORLD, "idempotencyKey": KEY}, {"ok": True, "commandId": "c"},
                      [{"worldId": WORLD, "idempotencyKey": "short"}]),
    "worlds/snapshots": ({"worldId": WORLD}, {"snapshots": [{"snapshotId": "s1", "role": "crew_replica", "sha256": "a" * 64,
                                                             "sizeBytes": 10, "hostEpoch": 2,
                                                             "createdAt": "2026-12-08T00:00:00+00:00"}]}, [{}]),
    "worlds/admin": ({"worldId": WORLD, "action": "kick", "steamId": STEAM, "idempotencyKey": KEY},
                     {"ok": True, "commandId": "c"},
                     [{"worldId": WORLD, "action": "kick", "idempotencyKey": KEY},
                      {"worldId": WORLD, "action": "broadcast", "idempotencyKey": KEY, "message": "a\nb"},
                      {"worldId": WORLD, "action": "players", "idempotencyKey": KEY, "steamId": STEAM},
                      {"worldId": WORLD, "action": "broadcast", "idempotencyKey": KEY, "message": "hi", "steamId": STEAM},
                      {"worldId": WORLD, "action": "kick", "idempotencyKey": KEY, "steamId": "123"}]),
    "worlds/admins": ({"worldId": WORLD}, {"admins": [{"userId": "u1", "displayName": "Anna", "steamIdSet": True}]}, [{}]),
    "worlds/steam-id": ({"worldId": WORLD, "steamId": None}, {"ok": True}, [{"worldId": WORLD, "steamId": "1"}]),
    "worlds/mark-stopped": ({"worldId": WORLD}, {"ok": True}, [{}]),
    "crews/create": ({"name": "Raiders"}, {"crewId": "c1"}, [{"name": "x" * 41}]),
    "crews/delete": ({"crewId": "c1"}, {"ok": True}, [{}]),
    "crews/leave": ({"crewId": "c1"}, {"ok": True}, [{}]),
    "crews/kick": ({"crewId": "c1", "userId": "u1"}, {"ok": True}, [{"crewId": "c1"}]),
    "crews/invite": ({"crewId": "c1"}, {"inviteCode": "ab12cd34"}, [{}]),
    "crews/invite-rotate": ({"crewId": "c1"}, {"inviteCode": "ab12cd35"}, [{}]),
    "social/friend-remove": ({"userId": "u1"}, {"ok": True}, [{}]),
    "social/block": ({"userId": "u1"}, {"ok": True}, [{}]),
    "social/unblock": ({"userId": "u1"}, {"ok": True}, [{}]),
    "social/blocked": ({}, {"blocked": [{"userId": "u1", "displayName": "Anna", "handle": "anna"}]}, [{"x": 1}]),
    "social/search": ({"query": "an"}, {"players": [{"userId": "u1", "displayName": "Anna", "handle": "anna",
                                                     "isFriend": False, "pending": None}]}, [{"query": "a"}]),
    "account/profile": ({}, {"displayName": "Alex", "handle": "alex", "appearOffline": False, "hostOptOut": False},
                        [{"x": 1}]),
    "account/profile-set": ({"handle": "new_name"}, {"ok": True}, [{}, {"handle": "Bad Name"}]),
    "devices/list": ({}, {"devices": [{"deviceId": "d1", "name": "Gaming PC", "isThisDevice": True,
                                       "lastSeenAt": "2026-12-08T00:00:00+00:00", "online": True,
                                       "agentVersion": "0.3.8", "revoked": False}]}, [{"x": 1}]),
    "devices/revoke": ({"deviceId": "d1"}, {"ok": True}, [{}]),
}


class SchemaTests(unittest.TestCase):
    def test_every_endpoint_has_cases_and_is_pinned(self):
        self.assertEqual(set(CASES), set(V28))
        pinned = json.loads((ROOT / "contracts" / "connect-wire.v2.json").read_text(encoding="utf-8"))["parity"]
        self.assertEqual(pinned["contractMinor"], 8)
        self.assertEqual(pinned["feature"], "appParity")
        for path, (request, reply) in V28.items():
            with self.subTest(path=path):
                self.assertEqual(pinned["endpoints"][path], {"request": request, "response": reply})

    def test_requests_are_strict_and_replies_are_checked(self):
        for path, (good, answer, bad) in CASES.items():
            request, reply = (Draft202012Validator(schema) for schema in V28[path])
            with self.subTest(path=path):
                self.assertTrue(request.is_valid(good))
                self.assertFalse(request.is_valid({**good, "contract": 2}))     # never "contract", nothing extra
                for item in bad:
                    self.assertFalse(request.is_valid(item), item)
                self.assertTrue(reply.is_valid(answer))
                self.assertTrue(reply.is_valid({**answer, "later": "fields are fine"}))


class ClientTests(unittest.TestCase):
    def test_calls_post_checked_bodies_and_read_checked_replies(self):
        social, opener = client({path: answer for path, (_, answer, _) in CASES.items()})
        for path, (good, answer, _) in CASES.items():
            with self.subTest(path=path):
                self.assertEqual(social.parity(path, good), answer)
                self.assertEqual(opener.requests[-1][:2], (path, good))

    def test_no_password_reaches_the_site_and_nulls_are_left_out(self):
        social, opener = client({"worlds/update": {"revision": 4}})
        social.parity("worlds/update", {"worldId": WORLD.upper(), "expectedRevision": 3, "name": None,
                                        "settings": {"MaxPlayers": 10, "ServerPassword": "secret",
                                                     "ServerAdminPassword": "x"}})
        self.assertEqual(opener.requests[-1][1], {"worldId": WORLD, "expectedRevision": 3,
                                                  "settings": {"MaxPlayers": 10}})

    def test_refusals_and_unknown_paths(self):
        social, _ = client({"worlds/update": (409, {"error": "stale_revision"})})
        with self.assertRaises(SocialError) as caught:
            social.parity("worlds/update", {"worldId": WORLD, "expectedRevision": 1})
        self.assertEqual(caught.exception.code, "stale_revision")
        with self.assertRaises(SocialError) as caught:
            social.parity("worlds/nuke", {})
        self.assertEqual(caught.exception.code, "invalid_request")
        with self.assertRaises(SocialError) as caught:
            social.parity("worlds/delete", {"worldId": WORLD})      # checked before anything is sent
        self.assertEqual(caught.exception.code, "invalid_request")
        odd, _ = client({"worlds/list": {"worlds": [{"worldId": "nope"}]}})
        self.assertEqual(odd.parity("worlds/list"), {"worlds": []})  # an unreadable world is left out


class FieldPresenceLogTests(unittest.TestCase):
    """Once per app run and endpoint, events.jsonl says whether the 2.13 fields came: present or absent, nothing else."""

    LIST = "33333333-3333-4333-8333-333333333333"

    def setUp(self):
        from sharever_connect import social
        social._FIELDS_NOTED.clear()
        self.addCleanup(social._FIELDS_NOTED.clear)

    def lines(self, replies, calls):
        social, _ = client(replies)
        with self.assertLogs("sharever_connect.contract", "INFO") as caught:
            import logging
            logging.getLogger("sharever_connect.contract").info("-")   # so a block with no line still passes
            for path, body in calls:
                social.parity(path, body)
        return [record.getMessage() for record in caught.records if record.getMessage() != "-"]

    def test_present_is_logged_once_per_endpoint_with_no_values(self):
        linked = {**SUMMARY, "modlistId": self.LIST, "modlistRevision": 3, "modlistSync": "follow",
                  "modlistLatestRevision": 4}
        device = dict(CASES["devices/list"][1]["devices"][0], linkedAt="2026-12-20T08:15:00+00:00")
        replies = {"worlds/list": {"worlds": [linked]}, "devices/list": {"devices": [device]},
                   "worlds/get": {**EDITABLE, "modlistId": self.LIST, "modlistRevision": 3, "modlistSync": "pinned",
                                  "modlistLatestRevision": 3},
                   "account/profile": CASES["account/profile"][1]}
        calls = [("worlds/list", {}), ("devices/list", {}), ("worlds/get", {"worldId": WORLD})] * 3
        lines = self.lines(replies, calls)
        self.assertEqual(lines, ["worlds/list fields: modlist link present", "devices/list: linkedAt present",
                                 "worlds/get fields: modlist link present"], "once each, however often it's read")
        text = " ".join(lines)
        for value in (self.LIST, self.LIST[:8], WORLD[:8], "Crew Island", "Gaming PC", "2026-12-20", "follow",
                      "pinned", "d1", "3", "4", "1"):
            self.assertNotIn(value, text)

    def test_absent_is_logged_and_an_empty_list_waits_for_one_with_entries(self):
        replies = {"worlds/list": {"worlds": []}, "devices/list": CASES["devices/list"][1],
                   "account/profile": CASES["account/profile"][1]}
        social, opener = client(replies)
        with self.assertLogs("sharever_connect.contract", "INFO") as caught:
            import logging
            logging.getLogger("sharever_connect.contract").info("-")
            social.parity("worlds/list", {})                      # no worlds: tells nothing yet
            opener.replies["worlds/list"] = {"worlds": [SUMMARY]}
            social.parity("worlds/list", {})
            social.parity("devices/list", {})
            social.parity("devices/list", {})
        self.assertEqual([r.getMessage() for r in caught.records if r.getMessage() != "-"],
                         ["worlds/list fields: modlist link absent", "devices/list: linkedAt absent"])
        import tempfile
        from sharever_connect.event_log import JsonLines
        with tempfile.TemporaryDirectory() as folder:
            sink = JsonLines(Path(folder) / "events.jsonl")   # what events.jsonl would hold (nothing is written)
            self.assertEqual({sink.record_for(r)["component"] for r in caught.records}, {"contract"})
            sink.close()


if __name__ == "__main__":
    unittest.main()
