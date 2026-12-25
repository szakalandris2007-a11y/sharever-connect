"""The site's own Connect contract (2.13, pinned verbatim) covers everything Connect sends."""

import hashlib
import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from sharever_connect import CONNECT_API_BASE
from sharever_connect.device_protocol import (
    ADMIN_COMMAND_TYPES, COMMAND_TYPES, ENDPOINTS, SITE_MINOR, V26_FEATURES, V27_FEATURES, V28_FEATURES)
from sharever_connect import social

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "contracts" / "connect-contract.v2.json"
SITE = json.loads(PIN.read_text(encoding="utf-8"))


class PinnedContractTests(unittest.TestCase):
    def test_the_pin_is_the_sites_2_13_export(self):
        # docs/connect-contract.v2.json of the sharever.app release published 22 Dec (Lovable a20e9b6)
        data = PIN.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(data).hexdigest(),
                         "fc911c1e0c4a2a7b5a2f31424fef3b26522b0b80fb86a55e2f28dd4e711c8ca6")
        self.assertEqual((SITE["contract"], SITE["contractMinor"]), (2, 13))
        # Connect handles 2.11-2.13 (effectiveStatus, finalSave, the stuck shapes), so it says contractMinor 13.
        self.assertEqual((2, 13), (SITE["contract"], SITE_MINOR))

    def test_connect_calls_the_api_at_base_url_plus_base_path(self):
        self.assertEqual(CONNECT_API_BASE, SITE["baseUrl"].rstrip("/") + SITE["basePath"])

    def test_every_endpoint_connect_calls_is_in_the_contract(self):
        paths = {*ENDPOINTS, *social.ENDPOINTS, *social._V26, "network/announce", "network/peers",
                 "network/leave", "network/joinable", "assistant/ask", "assistant/feedback"}
        # The in-game admin routes aren't on the site yet: exactly these, so that a new pin with them ends the exception
        # (0.5.6: and the ones that keep a deleted world for 7 days).
        from sharever_connect.parity import IN_GAME, TRASH
        self.assertEqual(sorted(paths - set(SITE["endpoints"])), sorted((*IN_GAME, *TRASH)))

    def test_connects_command_types_are_the_sites(self):
        self.assertEqual([*COMMAND_TYPES, *ADMIN_COMMAND_TYPES], SITE["commandTypes"])
        self.assertEqual(list(ADMIN_COMMAND_TYPES), SITE["adminCommandTypes"])

    def test_connects_strict_requests_fit_the_sites_schemas(self):
        # Each social request Connect checks before sending is also valid for the site.
        samples = {
            "social/friends": {}, "social/crews": {},
            "social/friend-request": {"handle": "alex"},
            "social/friend-respond": {"requestId": "6f1c2c1e-8f43-4d4b-9c1a-2b7f0f3d9a10", "accept": True},
        }
        for path, body in samples.items():
            with self.subTest(path=path):
                self.assertTrue(social._REQUESTS[path].is_valid(body))
                name = SITE["endpoints"][path][0]
                errors = [e.message for e in Draft202012Validator(SITE["schemas"][name]).iter_errors(body)]
                self.assertEqual(errors, [])

    def test_features_connect_advertises_are_well_formed_for_the_site(self):
        features = SITE["schemas"]["Capabilities"]["properties"]["features"]
        check = Draft202012Validator(features["items"])
        for name in ("worldReport", "commandLease", "deletedWorlds", "worldName", "snapshotManifest",
                     "handoverSource", "handoverTarget", *V26_FEATURES, *V27_FEATURES, *V28_FEATURES):
            self.assertTrue(check.is_valid(name), name)

LIST = "33333333-3333-4333-8333-333333333333"
LINK = {"modlistId": LIST, "modlistRevision": 3, "modlistSync": "follow", "modlistLatestRevision": 4}
UNLINKED = {"modlistId": None, "modlistRevision": None, "modlistSync": None, "modlistLatestRevision": None}
WRONG_LINK = ({"modlistSync": "other"}, {"modlistSync": True}, {"modlistId": "list-1"}, {"modlistId": 7},
              {"modlistRevision": 0}, {"modlistRevision": "3"}, {"modlistRevision": 2**53},
              {"modlistLatestRevision": -1}, {"modlistLatestRevision": 1.5}, {"modlistLatestRevision": "4"})
WRONG_LINKED_AT = (5, True, ["2026-12-20T08:15:00Z"], {"at": 1})


class PublishedFieldsTests(unittest.TestCase):
    """22 Dec release (2.13): worlds/list and worlds/get carry the world's mod list link (WorldModlistLink) and
    devices/list carries linkedAt. Connect's reply schemas take exactly what the pinned contract takes."""

    def site(self, name, *path):
        node = SITE["schemas"][name]
        for key in path:
            node = node[key]
        return node

    def places(self):
        from sharever_connect.parity import EDITABLE_WORLD, WORLD_SUMMARY
        return ((self.site("AppParityResponse_worlds_list", "properties", "worlds", "items"), WORLD_SUMMARY),
                (self.site("AppParityResponse_worlds_get"), EDITABLE_WORLD))

    def test_the_link_fields_are_optional_and_typed_alike_on_the_site_and_in_connect(self):
        from tests.test_parity import EDITABLE, SUMMARY
        for (site, ours), base in zip(self.places(), (SUMMARY, EDITABLE)):
            for key in LINK:
                self.assertNotIn(key, site["required"], "optional on the site")
                self.assertIn(key, ours["properties"])
                self.assertNotIn(key, ours["required"])
            ours = Draft202012Validator(ours)
            self.assertTrue(ours.is_valid(base), "absent is fine")
            for good in (LINK, UNLINKED, {"modlistSync": "pinned"}, {"modlistLatestRevision": None}):
                with self.subTest(good=good):
                    self.assertTrue(ours.is_valid({**base, **good}))
                    for key, value in good.items():
                        self.assertTrue(Draft202012Validator(site["properties"][key]).is_valid(value), key)
            for bad in WRONG_LINK:
                with self.subTest(bad=bad):
                    self.assertFalse(ours.is_valid({**base, **bad}))
                    for key, value in bad.items():
                        self.assertFalse(Draft202012Validator(site["properties"][key]).is_valid(value), key)

    def test_linked_at_is_optional_and_typed_alike_on_the_site_and_in_connect(self):
        from sharever_connect.parity import V28
        site = self.site("AppParityResponse_devices_list", "properties", "devices", "items")
        self.assertNotIn("linkedAt", site["required"])
        ours = Draft202012Validator(V28["devices/list"][1])
        device = {"deviceId": "d1", "name": "Gaming PC", "isThisDevice": False,
                  "lastSeenAt": "2026-12-22T13:32:00+00:00", "online": True, "agentVersion": "0.5.0", "revoked": False}
        self.assertTrue(ours.is_valid({"devices": [device]}), "absent is fine")
        for good in ("2026-12-20T08:15:00Z", None):
            self.assertTrue(ours.is_valid({"devices": [{**device, "linkedAt": good}]}))
            self.assertTrue(Draft202012Validator(site["properties"]["linkedAt"]).is_valid(good))
        for bad in WRONG_LINKED_AT:
            with self.subTest(bad=bad):
                self.assertFalse(ours.is_valid({"devices": [{**device, "linkedAt": bad}]}))
                self.assertFalse(Draft202012Validator(site["properties"]["linkedAt"]).is_valid(bad))

    def test_the_wire_pin_holds_the_same_reply_schemas(self):
        from sharever_connect.parity import V28
        wire = json.loads((ROOT / "contracts" / "connect-wire.v2.json").read_text(encoding="utf-8"))
        for path in ("worlds/list", "worlds/get", "devices/list"):
            self.assertEqual(wire["parity"]["endpoints"][path]["response"], V28[path][1], path)



if __name__ == "__main__":
    unittest.main()
