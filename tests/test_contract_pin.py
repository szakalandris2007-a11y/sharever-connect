"""The site's own Connect contract (2.10, pinned verbatim) covers everything Connect sends."""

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
    def test_the_pin_is_the_sites_2_10_export(self):
        data = PIN.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(data).hexdigest(),
                         "b897c0c50407e7eb72c383d3f7241540eda75b226c265b5668045a17e2942587")
        self.assertEqual((SITE["contract"], SITE["contractMinor"]), (2, 10))
        self.assertEqual(SITE_MINOR, SITE["contractMinor"])

    def test_connect_calls_the_api_at_base_url_plus_base_path(self):
        self.assertEqual(CONNECT_API_BASE, SITE["baseUrl"].rstrip("/") + SITE["basePath"])

    def test_every_endpoint_connect_calls_is_in_the_contract(self):
        paths = {*ENDPOINTS, *social.ENDPOINTS, *social._V26, "network/announce", "network/peers",
                 "network/leave", "network/joinable", "assistant/ask", "assistant/feedback"}
        self.assertEqual(sorted(paths - set(SITE["endpoints"])), [])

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


if __name__ == "__main__":
    unittest.main()
