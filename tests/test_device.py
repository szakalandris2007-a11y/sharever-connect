import base64
import contextlib
import ctypes
import hashlib
import json
import os
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from sharever_connect.device_protocol import MINOR, Reply, decode_reply, new_pkce, validate
from sharever_connect.device_session import ConnectionState, DeviceSession
from sharever_connect.device_store import (BEFORE, OLD as OLD_KEY, Credential, CredentialBusyError,
                                           CredentialStorageError, CredentialStore)
from tests.fake_keys import FakeKeys

ID = "51a2315e-1400-4b79-9caa-3d68b48fe620"
PAIR_ID = "010d414d-f430-4524-9c54-21eb9ad834b1"
OLD, NEW = "shvd_" + "a" * 64, "shvd_" + "b" * 64
SCOPES = ("heartbeat", "commands:read", "commands:report")
TIME = 1_800_000_000
HEADERS = {"content-type": "application/json", "cache-control": "no-store", "x-sharever-contract": "2"}


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def wire(endpoint, status, data, headers=None):
    return decode_reply(endpoint, status, HEADERS | (headers or {}), json.dumps(data).encode(), TIME)


class Fixture(FakeKeys):
    def __init__(self):
        self.tick = 0
        self.timer = None
        self.requests = []
        self.credential = None
        self.fail_writes = False

    def request(self, endpoint, body, token, done):
        request = [endpoint, body, token, done, False]
        self.requests.append(request)

        def cancel():
            request[-1] = True

        return cancel

    def after(self, delay, action):
        scheduled = (self.tick + delay, action)
        self.timer = scheduled

        def cancel():
            if self.timer is scheduled:
                self.timer = None

        return cancel

    def advance(self, seconds):
        end = self.tick + seconds
        while self.timer and self.timer[0] <= end:
            self.tick, action = self.timer
            self.timer = None
            action()
        self.tick = end

    def session(self, version="0.2.0"):
        return DeviceSession(self, self, self.after, agent_version=version, monotonic=lambda: self.tick,
                             wall_time=lambda: TIME + self.tick, device_name="Disposable test PC")


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.session = self.f.session()

    def reply(self, endpoint, status, data, headers=None):
        request = self.f.requests[-1]
        self.assertEqual(request[0], endpoint)
        request[3](wire(endpoint, status, data, headers))

    def begin(self, expires=600):
        self.session.begin_pairing()
        self.reply("pair/start", 200, {"pairingId": PAIR_ID, "userCode": "ABCD-2345",
                                       "expiresAt": stamp(TIME + expires), "pollIntervalSec": 5})

    def heartbeat(self, interval=60, lifetime=90 * 86400, minor=2, **extra):
        self.reply("heartbeat", 200, {
            "serverTime": stamp(TIME + self.f.tick), "pendingCommands": 0, "nextHeartbeatSec": interval,
            "credentialExpiresAt": stamp(TIME + lifetime), "uncertainCommands": [],
            "supersededWorlds": [], "contractMinor": minor, "handovers": [], **extra,
        })

    def test_the_sites_own_contract_minor_is_kept_for_pages_that_need_it(self):
        changes = []
        self.session.on_change = changes.append
        self.seed()
        self.heartbeat(5, minor=3)
        self.assertEqual(self.session.site_minor, 3)
        self.f.advance(5)
        before = len(changes)
        self.heartbeat(5, minor=4)
        self.assertEqual(self.session.site_minor, 4)    # Friends is gated on this
        self.assertEqual(self.session.server_minor, MINOR)  # the command contract stays capped
        self.assertGreater(len(changes), before)        # pages gated on it look again
        self.f.advance(5)
        before = len(changes)
        self.heartbeat(5, minor=4)
        self.assertEqual(len(changes), before)

    def test_how_far_this_pcs_clock_is_off(self):
        self.seed()
        for ahead, kept in ((0, 0), (4, 0), (-9, 0), (3600, 3600), (3607, 3600), (-7200, -7200), (2, 2)):
            self.heartbeat(5, serverTime=stamp(TIME + self.f.tick - ahead))
            self.assertEqual(self.session.clock_ahead, kept, "a few seconds are only the answer's way here")
            self.f.advance(5)

    def test_a_name_saved_here_shows_at_once_and_an_older_answer_does_not_undo_it(self):
        self.seed()
        self.heartbeat(5, account={"displayName": "Old Name"})
        changes = []
        self.session.on_change = changes.append
        self.f.advance(5)                         # a heartbeat is on its way
        self.session.name_saved("New Name")
        self.assertEqual((self.session.account_display_name, len(changes)), ("New Name", 1))
        self.heartbeat(5, account={"displayName": "Old Name"})   # it left before the save
        self.assertEqual(self.session.account_display_name, "New Name")
        self.f.advance(5)
        self.heartbeat(5, account={"displayName": "Web Name"})   # changed on the website later
        self.assertEqual(self.session.account_display_name, "Web Name")

    def test_account_name_from_heartbeat_is_optional_validated_and_memory_only(self):
        changes = []
        self.session.on_change = changes.append
        self.seed()
        self.heartbeat(5)  # older server: no account field
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
        self.assertIsNone(self.session.account_display_name)
        self.f.advance(5)
        before = len(changes)
        self.heartbeat(5, account={"displayName": "  Zoë  ", "handle": "alex"})
        self.assertEqual(self.session.account_display_name, "Zoë")
        self.assertEqual(len(changes), before + 1)  # views refresh when the name changes
        self.assertNotIn("Zoë", repr(self.f.credential))  # never persisted with the credential
        for invalid in ({"displayName": "x" * 41, "handle": None}, {"displayName": 7}, {"displayName": "   "},
                        {"displayName": "a\nb"}, {"displayName": "me@example.com"},
                        {"handle": "alex"}, "Zoë", None):
            with self.subTest(invalid=invalid):
                self.f.advance(5)
                self.heartbeat(5, account=invalid)
                self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
                self.assertIsNone(self.session.account_display_name)
                self.f.advance(5)
                self.heartbeat(5, account={"displayName": "Zoë", "handle": None})
                self.assertEqual(self.session.account_display_name, "Zoë")
        self.f.advance(5)
        self.reply("heartbeat", 401, {"error": "unauthorized"})  # revoked on the website
        self.assertIsNone(self.session.account_display_name)

    def test_check_now_asks_right_away_at_most_every_15_seconds_and_says_unlinked(self):
        # Two-PC test: a 401 from another Sharever call must not wait for the next scheduled heartbeat.
        self.seed()
        self.heartbeat(300)
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
        sent = len(self.f.requests)
        self.assertTrue(self.session.check_now())
        self.f.advance(0)
        self.assertEqual((len(self.f.requests), self.f.requests[-1][0]), (sent + 1, "heartbeat"))
        self.heartbeat(300)
        self.assertFalse(self.session.check_now())  # at most every 15 seconds
        self.f.advance(16)
        self.assertTrue(self.session.check_now())
        self.f.advance(0)
        self.reply("heartbeat", 401, {"error": "unauthorized"})
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)
        self.assertIn("signed out on Sharever", self.session.connection.detail)
        self.assertFalse(self.session.check_now())  # nothing to check without a link

    def test_a_refused_credential_says_why_and_an_expired_one_renews_quietly(self):
        self.seed()
        self.heartbeat(300)
        self.assertTrue(self.session.check_now())
        self.f.advance(0)
        self.reply("heartbeat", 401, {"error": "unauthorized", "reason": "expired"})   # 2.10
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
        self.f.advance(0)
        self.assertEqual(self.f.requests[-1][0], "credential/rotate")           # renewing, not unlinking
        self.reply("credential/rotate", 401, {"error": "unauthorized", "reason": "revoked"})
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)
        self.assertIn("removed from your account", self.session.connection.detail)

    def test_a_web_world_change_is_reported_within_seconds(self):
        # A world stopped in Connect must not stay "running" on sharever.app until the next heartbeat.
        self.seed()
        self.heartbeat(300)
        sent = len(self.f.requests)
        self.assertTrue(self.session.report_now())
        self.f.advance(0)
        self.assertEqual((len(self.f.requests), self.f.requests[-1][0]), (sent + 1, "heartbeat"))
        self.assertTrue(self.session.report_now())             # again while that one is on its way
        self.heartbeat(300)
        self.f.advance(1)
        self.assertEqual(len(self.f.requests), sent + 1)
        self.f.advance(1)                                      # sent right after, two seconds apart
        self.assertEqual((len(self.f.requests), self.f.requests[-1][0]), (sent + 2, "heartbeat"))
        self.heartbeat(300)
        self.assertTrue(self.session.report_now())
        self.f.advance(1)
        self.assertEqual(len(self.f.requests), sent + 2)       # at most every two seconds
        self.f.advance(3)
        self.assertEqual(len(self.f.requests), sent + 3)
        self.reply("heartbeat", 401, {"error": "unauthorized"})
        self.assertFalse(self.session.report_now())            # nothing to tell without a link

    def test_an_uncertain_admin_command_keeps_the_heartbeat_readable(self):
        # A kick left uncertain must not turn every heartbeat into a protocol error (live site, 0.3.7).
        self.seed()
        self.heartbeat(60, uncertainCommands=[{
            "commandId": "6f1c2b8e-2d4a-4c1e-9b7a-3e5f6a7b8c9d", "idempotencyKey": "k-1",
            "type": "world.kick", "worldId": "313dd61d-1683-4022-a691-4919f2d121f2"}])
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)

    def test_world_requests_and_appear_offline_are_offered_to_a_2_6_site(self):
        def features():
            return self.f.requests[-1][1]["reported"]["capabilities"]["features"]

        changes = []
        self.session.on_change = changes.append
        self.session.command_worker_enabled = True
        self.seed()
        self.assertNotIn("worldRequests", features())
        self.heartbeat(5, minor=5, appearOffline=True)
        self.assertIsNone(self.session.appear_offline)          # not asked for: ignored
        self.f.advance(5)
        self.assertNotIn("worldRequests", features())
        self.heartbeat(5, minor=6)
        self.f.advance(5)
        self.assertIn("worldRequests", features())
        self.assertIn("presenceVisibility", features())
        self.assertEqual(self.f.requests[-1][1]["reported"]["capabilities"]["contractMinor"], 6)
        validate("Heartbeat", self.f.requests[-1][1])
        before = len(changes)
        self.heartbeat(5, minor=6, appearOffline=True)
        self.assertIs(self.session.appear_offline, True)
        self.assertGreater(len(changes), before)                # the switch in the sidebar follows
        self.f.advance(5)
        self.f.requests[-1][3](Reply(400, error="invalid_request"))   # the site refused them after all
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
        self.assertTrue(self.session.requests_refused)
        self.assertFalse(self.session.admin_refused)            # the admin commands stay
        self.f.advance(1)
        self.assertNotIn("worldRequests", features())
        self.assertIn("worldName", features())

    def test_crew_copies_are_reported_to_a_2_7_site_only(self):
        def sent():
            return self.f.requests[-1][1]["reported"]

        replica = {"d1c2b3d4-4e5f-4a6b-8c7d-9e0f1a2b3c4d": {"sha256": "a" * 64, "sizeBytes": 10, "hostEpoch": 2, "savedAt": "2026-12-08T00:00:00Z"}}
        self.session.reported_replicas = lambda: replica
        self.session.command_worker_enabled = True
        self.seed()
        self.heartbeat(5, minor=6)
        self.f.advance(5)
        self.assertNotIn("crewReplicas", sent()["capabilities"]["features"])
        self.assertNotIn("replicas", sent())
        self.heartbeat(5, minor=7)
        self.f.advance(5)
        self.assertIn("crewReplicas", sent()["capabilities"]["features"])
        self.assertEqual(sent()["capabilities"]["contractMinor"], 7)
        self.assertEqual(sent()["replicas"], replica)
        validate("Heartbeat", self.f.requests[-1][1])
        self.f.requests[-1][3](Reply(400, error="invalid_request"))
        self.assertTrue(self.session.crew_refused)
        self.assertFalse(self.session.requests_refused)        # 2.6 stays
        self.f.advance(1)
        self.assertNotIn("replicas", sent())
        self.assertIn("worldRequests", sent()["capabilities"]["features"])
        self.assertEqual(sent()["capabilities"]["contractMinor"], 6)

    def test_app_parity_is_offered_to_a_2_8_site_and_falls_back_to_2_7(self):
        def sent():
            return self.f.requests[-1][1]["reported"]

        self.session.command_worker_enabled = True
        self.seed()
        self.heartbeat(5, minor=7)
        self.f.advance(5)
        self.assertNotIn("appParity", sent()["capabilities"]["features"])
        self.assertFalse(self.session.app_parity)
        self.heartbeat(5, minor=8)
        self.f.advance(5)
        self.assertIn("appParity", sent()["capabilities"]["features"])
        self.assertEqual(sent()["capabilities"]["contractMinor"], 8)
        self.assertTrue(self.session.app_parity)
        validate("Heartbeat", self.f.requests[-1][1])
        self.f.requests[-1][3](Reply(400, error="invalid_request"))
        self.assertTrue(self.session.parity_refused)
        self.assertFalse(self.session.crew_refused)            # 2.7 stays
        self.f.advance(1)
        self.assertEqual(sent()["capabilities"]["contractMinor"], 7)
        self.assertIn("crewReplicas", sent()["capabilities"]["features"])

    def test_the_full_list_is_offered_at_once_after_the_site_says_it_takes_it(self):
        def sent():
            return self.f.requests[-1][1]["reported"]

        self.session.command_worker_enabled = True
        self.seed()
        self.assertFalse(self.session.parity_pending())
        count = len(self.f.requests)
        self.heartbeat(60, minor=13)            # the first answer: a 2.13 site, the next beat in 60 s
        self.assertTrue(self.session.parity_pending())
        self.f.advance(0)                        # offered again at once, not after 60 s (the window waits)
        self.assertGreater(len(self.f.requests), count + 0)
        self.assertIn("appParity", sent()["capabilities"]["features"])
        self.assertTrue(self.session.app_parity)
        self.assertFalse(self.session.parity_pending())

    def test_a_2_10_site_hears_contract_minor_10_and_the_heartbeat_fits_its_schema(self):
        from jsonschema import Draft202012Validator

        site = json.loads((Path(__file__).resolve().parents[1] / "contracts" / "connect-contract.v2.json")
                          .read_text(encoding="utf-8"))
        self.session.command_worker_enabled = True
        self.seed()
        self.heartbeat(5, minor=10)
        self.f.advance(5)
        sent = self.f.requests[-1][1]
        self.assertEqual(sent["reported"]["capabilities"]["contractMinor"], 10)
        self.assertIn("appParity", sent["reported"]["capabilities"]["features"])
        self.assertIs(sent["reported"]["capabilities"]["games"]["ark_se"]["adminsPerWorld"], True)
        validate("Heartbeat", sent)
        errors = [error.message for error in Draft202012Validator(site["schemas"]["Heartbeat"]).iter_errors(sent)]
        self.assertEqual(errors, [])
        self.heartbeat(5, minor=9)                    # a 2.9 site still hears 8
        self.f.advance(5)
        self.assertEqual(self.f.requests[-1][1]["reported"]["capabilities"]["contractMinor"], 8)

    def test_a_refused_admin_command_list_falls_back_without_dropping_the_connection(self):
        def commands():
            return self.f.requests[-1][1]["reported"]["capabilities"]["games"]["ark_se"]["commands"]

        def features():
            return self.f.requests[-1][1]["reported"]["capabilities"]["features"]

        self.session.command_worker_enabled = True
        self.seed()
        self.assertNotIn("world.players", commands())
        self.assertNotIn("worldName", features())
        self.heartbeat(5, minor=3)
        for error in ("invalid_request", "protocol_error"):
            with self.subTest(error=error):
                self.session.admin_refused = False
                self.f.advance(5)
                self.assertIn("world.players", commands())
                self.assertIn("worldName", features())
                self.f.requests[-1][3](Reply(400, error=error))
                self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
                self.f.advance(1)
                self.assertNotIn("world.players", commands())
                self.assertNotIn("adminsPerWorld",
                                 self.f.requests[-1][1]["reported"]["capabilities"]["games"]["ark_se"])
                self.assertNotIn("worldName", features())
                self.heartbeat(5, minor=3)
                self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
                self.f.advance(5)
                self.assertNotIn("world.players", commands())
                self.heartbeat(5, minor=3)
        self.f.advance(5)
        self.assertNotIn("world.players", commands())
        # Without the admin list, a refused heartbeat still counts as a lost connection.
        self.f.requests[-1][3](Reply(400, error="invalid_request"))
        self.assertEqual(self.session.connection.state, ConnectionState.LOST)

    def test_world_report_checks_current_authorization_and_respects_host_scope_errors(self):
        body = {"contract": 2, "worldId": ID, "hostEpoch": 1, "branch": "public", "mods": []}
        results = []
        self.assertFalse(self.session.report_world(body, results.append))
        self.f.credential = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, "0.2.0")
        self.session.start()
        self.heartbeat()
        self.assertTrue(self.session.report_world(body, results.append))
        self.assertEqual(self.f.requests[-1][1:3], [body, OLD])
        self.reply("worlds/report", 403, {"error": "forbidden"})
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
        self.assertEqual(results[-1].error, "forbidden")
        self.assertFalse(self.session.report_world(body, results.append))
        self.f.advance(4)
        self.assertTrue(self.session.report_world(body, results.append))
        self.reply("worlds/report", 401, {"error": "unauthorized"})
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)

    def test_handover_features_and_snapshot_report(self):
        self.f.credential = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, "0.2.0")
        self.session.command_worker_enabled = True
        self.session.start()
        features = self.f.requests[-1][1]["reported"]["capabilities"]["features"]
        self.assertEqual(features, ["worldReport", "commandLease", "deletedWorlds"])  # no transport: no handover features
        self.session.extra_features = lambda: ("snapshotManifest", "handoverSource", "handoverTarget", "bogus")
        self.heartbeat(5)
        self.f.advance(6)
        while self.f.requests[-1][0] != "heartbeat":
            self.f.advance(1)
        features = self.f.requests[-1][1]["reported"]["capabilities"]["features"]
        self.assertEqual(features, ["worldReport", "commandLease", "deletedWorlds", "snapshotManifest",
                                    "handoverSource", "handoverTarget"])
        self.heartbeat(60)
        body = {"contract": 2, "worldId": ID, "hostEpoch": 1, "role": "source", "sha256": "a" * 64, "sizeBytes": 10}
        results = []
        self.assertTrue(self.session.report_snapshot(body, results.append))
        self.assertFalse(self.session.report_snapshot(body, results.append))  # one at a time
        self.assertEqual(self.f.requests[-1][:3], ["snapshots/report", body, OLD])
        self.reply("snapshots/report", 200, {"snapshotId": PAIR_ID})
        self.assertEqual((results[-1].error, results[-1].body), ("", {"snapshotId": PAIR_ID}))

    def seed(self, version="0.2.0", pending=False):
        self.f.credential = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, version, pending)
        self.session.start()

    def redeem(self):
        self.reply("pair/redeem", 200, {"deviceId": ID, "deviceCredential": OLD,
                                       "credentialExpiresAt": stamp(TIME + 90 * 86400), "scopes": list(SCOPES)})

    def test_pkce_entropy_and_challenge(self):
        verifier, challenge = new_pkce()
        self.assertNotEqual(verifier, new_pkce()[0])
        self.assertEqual(len(verifier), 64)
        self.assertEqual(challenge, base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="))

    def test_pairing_wait_then_authenticated_adaptive_heartbeat(self):
        self.begin()
        self.assertEqual(self.session.connection.code, "ABCD-2345")
        self.f.advance(4.9)
        self.assertEqual(len(self.f.requests), 1)
        self.f.advance(0.1)
        original, redeem = self.f.requests
        verifier = redeem[1]["codeVerifier"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(challenge, original[1]["codeChallenge"])
        self.assertIsNone(redeem[2])
        self.redeem()
        self.assertEqual(self.f.credential.token, OLD)
        self.assertEqual(self.f.requests[-1][2], OLD)
        self.assertEqual(self.f.requests[-1][1]["reported"], {"capabilities": {"contractMinor": MINOR}})
        self.assertFalse(self.session.has_current_authorization)
        self.heartbeat(5, minor=MINOR + 1)
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
        self.assertEqual(self.session.server_minor, MINOR)
        self.assertTrue(self.session.has_current_authorization)
        self.f.advance(5)
        self.heartbeat(60)
        self.assertEqual(self.f.timer[0], self.f.tick + 60)

    def test_slow_down_and_rate_limit_respect_deadline(self):
        self.begin(expires=55)
        self.f.advance(5)
        self.reply("pair/redeem", 400, {"error": "authorization_pending"})
        self.f.advance(5)
        self.reply("pair/redeem", 400, {"error": "slow_down"})
        self.assertEqual(self.f.timer[0], 20)
        self.f.advance(10)
        self.reply("pair/redeem", 429, {"error": "rate_limited"}, {"retry-after": "120"})
        self.f.advance(35)
        self.assertEqual(len(self.f.requests), 4)
        self.assertEqual(self.session.connection.state, ConnectionState.NOT_CONNECTED)
        self.assertIsNone(self.session.connection.code)

    def test_wrong_verifier_denied_and_duplicate_share_generic_response(self):
        for scenario in ("wrong verifier", "denied", "duplicate redemption"):
            with self.subTest(scenario=scenario):
                self.begin()
                self.f.advance(5)
                self.reply("pair/redeem", 400, {"error": "invalid_grant"})
                self.assertEqual(self.session.connection.state, ConnectionState.NOT_CONNECTED)
                self.assertIsNone(self.f.credential)
                self.assertIsNone(self.f.timer)

    def test_cancel_drops_late_redemption_and_credential(self):
        self.begin()
        self.f.advance(5)
        self.session.cancel_pairing()
        self.assertTrue(self.f.requests[-1][-1])
        self.redeem()
        self.assertIsNone(self.f.credential)
        self.assertIsNone(self.session.connection.code)

    def test_hanging_redemption_is_canceled_at_code_expiry(self):
        self.begin(expires=7)
        self.f.advance(7)
        self.assertTrue(self.f.requests[-1][-1])
        self.assertEqual(self.session.connection.state, ConnectionState.NOT_CONNECTED)

    def test_lost_redeem_response_followed_by_invalid_grant(self):
        self.begin()
        self.f.advance(5)
        self.f.requests[-1][3](Reply())
        self.f.advance(10)
        self.reply("pair/redeem", 400, {"error": "invalid_grant"})
        self.assertIn("listed twice", self.session.connection.detail)
        self.assertIsNone(self.f.credential)

    def test_a_key_that_ran_out_by_this_pcs_clock_is_left_to_sharever_app(self):
        # A PC whose clock jumped a year ahead must not lose the only key of its account.
        self.f.credential = Credential(ID, OLD, stamp(TIME - 1), SCOPES, "0.2.0")
        self.session.start()
        self.assertFalse(self.session.has_current_authorization)
        self.assertIsNone(self.session.network_token())
        self.assertEqual(self.f.requests[-1][0::2][:2], ["heartbeat", OLD])
        self.heartbeat()                                                 # it's the clock that was wrong
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
        self.assertTrue(self.session.has_current_authorization)
        self.f.advance(60)
        self.reply("heartbeat", 401, {"error": "unauthorized", "reason": "expired"})
        self.reply("credential/rotate", 401, {"error": "unauthorized", "reason": "expired"})
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)
        self.assertIsNone(self.f.credential)                             # and now it really ran out

    def test_revocation_disables_authorization_and_repair_never_sends_old_token(self):
        self.seed()
        self.heartbeat(5)
        self.assertTrue(self.session.has_current_authorization)
        self.f.advance(5)
        self.reply("heartbeat", 401, {"error": "unauthorized", "reason": "revoked"})
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)
        self.assertFalse(self.session.has_current_authorization)
        self.assertIsNone(self.f.credential)
        self.begin()
        self.assertIsNone(self.f.requests[-1][2])

    def test_heartbeat_disconnect_and_rate_limited_recovery(self):
        self.seed()
        self.heartbeat(5)
        self.f.advance(5)
        self.reply("heartbeat", 429, {}, {"retry-after": "65"})
        self.assertEqual(self.session.connection.state, ConnectionState.LOST)
        self.assertFalse(self.session.has_current_authorization)
        self.f.advance(64)
        self.assertEqual(len(self.f.requests), 2)
        self.f.advance(1)
        self.heartbeat()
        self.assertTrue(self.session.has_current_authorization)

    def test_rotation_before_expiry_replaces_durably_and_retains_scopes(self):
        self.seed(version="0.1.0")
        self.heartbeat(5, lifetime=13 * 86400)
        self.assertTrue(self.f.credential.rotation_pending)
        self.assertFalse(self.session.has_current_authorization)
        self.reply("credential/rotate", 200, {"deviceId": ID, "deviceCredential": NEW,
                                               "credentialExpiresAt": stamp(TIME + 90 * 86400)})
        self.assertEqual(self.f.credential, Credential(ID, NEW, stamp(TIME + 90 * 86400), SCOPES, "0.2.0"))
        self.assertFalse(self.session.has_current_authorization)
        # Checked right away, not a heartbeat interval later (a minute of "Checking…" after each update).
        self.assertEqual((self.f.requests[-1][0], self.f.requests[-1][2]), ("heartbeat", NEW))
        self.heartbeat()
        self.assertTrue(self.session.has_current_authorization)

    def test_a_refusal_without_a_reason_leaves_the_saved_key_for_the_next_start(self):
        self.seed()
        self.heartbeat(5)
        saved = self.f.credential
        self.f.advance(5)
        self.reply("heartbeat", 401, {"error": "unauthorized"})
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)
        self.assertFalse(self.session.has_key)
        self.assertEqual(self.f.credential, saved)
        again = self.f.session()
        again.start()
        self.session = again
        self.heartbeat()
        self.assertEqual(again.connection.state, ConnectionState.CONNECTED)

    def test_a_401_that_is_not_connects_own_answer_is_a_lost_connection(self):
        # The hosting in front of sharever.app or a hotel's page can say 401 too: it says nothing about the key.
        self.seed()
        self.heartbeat(5)
        self.f.advance(5)
        self.f.requests[-1][3](decode_reply("heartbeat", 401, {"content-type": "text/html"}, b"<html>", TIME))
        self.assertEqual(self.session.connection.state, ConnectionState.LOST)
        self.assertTrue(self.session.has_key)
        self.f.advance(5)
        self.heartbeat()
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)

    def test_a_key_that_does_not_open_at_start_is_looked_at_again(self):
        self.f.credential = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, "0.2.0")
        self.f.fail_reads = 3
        self.session.start()
        self.assertEqual(self.session.connection.state, ConnectionState.LOST)     # no sign-in screen yet
        self.f.advance(2)
        self.assertEqual(self.f.requests[-1][0::2][:2], ["heartbeat", OLD])
        self.assertIsNone(self.session.signed_out_reason)

    def test_a_key_that_opens_later_is_used_instead_of_a_new_one(self):
        self.f.credential = saved = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, "0.2.0")
        self.f.fail_reads = 6
        self.session.start()
        self.f.advance(10)
        self.assertEqual((self.session.connection.state, self.session.signed_out_reason),
                         (ConnectionState.RECONNECT, "unreadable"))
        self.assertFalse(self.session.find_key())            # still held
        self.assertEqual((self.f.requests, self.f.credential), ([], saved))
        self.assertTrue(self.session.can_keep_key())
        self.assertEqual(self.f.credential, saved)           # asking whether a key could be saved changes nothing
        self.assertTrue(self.session.find_key())
        self.heartbeat()
        self.assertEqual((self.session.connection.state, self.session.signed_out_reason),
                         (ConnectionState.CONNECTED, None))
        self.assertEqual(self.f.credential, saved)

    def test_an_empty_store_after_a_held_one_means_not_signed_in(self):
        self.f.fail_reads = 1
        self.session.start()
        self.f.advance(1)
        self.assertEqual(self.session.connection.state, ConnectionState.NOT_CONNECTED)

    def test_signing_in_puts_the_key_it_replaces_aside_and_signing_out_removes_both(self):
        self.seed()
        self.heartbeat(5)
        saved = self.f.credential
        self.f.advance(5)
        self.reply("heartbeat", 401, {"error": "unauthorized"})
        self.begin()
        self.f.advance(5)
        self.reply("pair/redeem", 200, {"deviceId": ID, "deviceCredential": NEW,
                                       "credentialExpiresAt": stamp(TIME + 90 * 86400), "scopes": list(SCOPES)})
        self.assertEqual((self.f.credential.token, self.f.kept(OLD_KEY)), (NEW, saved))
        self.session.sign_out()
        self.assertEqual((self.f.credential, self.f.aside()), (None, {}))

    def test_a_new_key_is_saved_again_while_another_program_holds_the_file(self):
        self.begin()
        self.f.advance(5)
        self.f.fail_writes = True
        self.redeem()
        self.f.advance(3)
        self.assertEqual((self.f.credential, self.session.pairing_failure), (None, None))
        self.f.fail_writes = False
        self.f.advance(5)
        self.assertEqual(self.f.credential.token, OLD)
        self.heartbeat()
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)

    def test_a_new_key_that_can_not_be_saved_for_half_a_minute_says_so(self):
        self.begin()
        self.f.advance(5)
        self.f.fail_writes = True
        self.redeem()
        self.f.advance(31)
        self.assertEqual((self.session.connection.state, self.session.pairing_failure),
                         (ConnectionState.RECONNECT, "save_failed"))

    def test_asking_again_never_takes_the_key_away_by_itself(self):
        self.assertFalse(self.session.ask_again())           # no key: the sign-in screens
        self.seed()
        self.heartbeat(300)
        sent = len(self.f.requests)
        self.assertTrue(self.session.ask_again())
        self.f.advance(0)
        self.assertEqual((len(self.f.requests), self.f.requests[-1][0]), (sent + 1, "heartbeat"))
        self.heartbeat(300)
        self.assertTrue(self.session.ask_again())
        self.f.advance(0)
        self.assertEqual(len(self.f.requests), sent + 1)     # not at every press
        self.assertEqual(self.f.credential.token, OLD)

    def rotate(self):
        self.seed(version="0.1.0")
        self.heartbeat(5, lifetime=13 * 86400)
        self.reply("credential/rotate", 200, {"deviceId": ID, "deviceCredential": NEW,
                                               "credentialExpiresAt": stamp(TIME + 90 * 86400)})

    def test_the_key_before_a_renewed_one_is_kept_until_that_was_used(self):
        self.rotate()
        self.assertEqual((self.f.credential.token, self.f.kept(BEFORE).token), (NEW, OLD))
        self.heartbeat()
        self.assertIsNone(self.f.kept(BEFORE))
        self.f.advance(60)
        self.reply("heartbeat", 401, {"error": "unauthorized", "reason": "revoked"})
        self.assertIsNone(self.f.credential)                 # nothing older comes back

    def test_a_renewed_key_nobody_used_in_time_gives_way_to_the_one_before(self):
        # The network went away right after the renewal, or the PC: after ten minutes only the old key works.
        self.rotate()
        restarted = self.f.session()
        restarted.start()
        self.session = restarted
        self.assertEqual(self.f.requests[-1][2], NEW)
        self.reply("heartbeat", 401, {"error": "unauthorized"})
        self.assertEqual(self.f.requests[-1][0::2][:2], ["heartbeat", OLD])
        self.assertEqual((self.f.credential.token, self.f.kept(BEFORE)), (OLD, None))
        self.heartbeat()
        self.assertEqual(restarted.connection.state, ConnectionState.CONNECTED)

    def test_a_key_that_ran_out_is_renewed_again_when_the_answer_got_lost(self):
        self.seed()
        self.reply("heartbeat", 401, {"error": "unauthorized", "reason": "expired"})
        self.f.requests[-1][3](Reply())                      # credential/rotate, and no answer
        self.f.advance(5)
        self.reply("heartbeat", 401, {"error": "unauthorized", "reason": "expired"})
        self.assertEqual(self.session.connection.state, ConnectionState.LOST)
        self.assertEqual(self.f.credential.token, OLD)
        while self.f.requests[-1][0] == "heartbeat":
            self.f.advance(10)
            if self.f.requests[-1][0] == "heartbeat" and self.f.timer is None:
                self.reply("heartbeat", 401, {"error": "unauthorized", "reason": "expired"})
        self.assertGreaterEqual(self.f.tick, 60)
        self.reply("credential/rotate", 200, {"deviceId": ID, "deviceCredential": NEW,
                                               "credentialExpiresAt": stamp(TIME + 90 * 86400)})
        self.heartbeat()
        self.assertEqual((self.session.connection.state, self.f.credential.token), (ConnectionState.CONNECTED, NEW))

    def test_the_key_before_is_not_given_up_while_another_program_holds_a_file(self):
        for held in ("before", "all"):
            with self.subTest(held=held):
                self.setUp()
                self.rotate()
                self.reply("heartbeat", 401, {"error": "unauthorized", "reason": "expired"})
                if held == "before":
                    self.f.held = (BEFORE,)
                else:
                    self.f.fail_writes = True
                self.reply("credential/rotate", 401, {"error": "unauthorized", "reason": "expired"})
                self.assertEqual(self.session.connection.state, ConnectionState.LOST)
                self.assertTrue(self.session.has_key)
                self.f.held, self.f.fail_writes = (), False
                while self.f.requests[-1][2] == NEW:
                    self.f.advance(10)
                    if self.f.timer is None:
                        self.reply(self.f.requests[-1][0], 401, {"error": "unauthorized", "reason": "expired"})
                self.assertEqual(self.f.requests[-1][0::2][:2], ["heartbeat", OLD])
                self.heartbeat()
                self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
                self.assertEqual(self.f.credential.token, OLD)

    def test_a_new_key_is_not_lost_by_cancel_while_it_is_being_saved(self):
        self.begin()
        self.f.advance(5)
        self.f.fail_writes = True
        self.redeem()
        self.f.advance(3)
        self.session.cancel_pairing()
        self.f.advance(40)
        self.assertFalse(self.session.find_key())            # still can't be saved
        self.f.fail_writes = False
        self.assertTrue(self.session.find_key())
        self.assertEqual(self.f.credential.token, OLD)
        self.heartbeat()
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)

    def test_signing_out_is_finished_when_the_file_is_free(self):
        self.seed()
        self.heartbeat()
        self.f.fail_writes = True
        self.session.sign_out()
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)
        self.assertIn("couldn’t clear", self.session.connection.detail)
        self.f.fail_writes = False
        self.f.advance(1)
        self.assertIsNone(self.f.credential)

    def test_the_way_back_to_the_key_before_is_taken_once(self):
        self.rotate()
        self.reply("heartbeat", 401, {"error": "unauthorized"})
        self.reply("heartbeat", 401, {"error": "unauthorized"})
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)
        self.assertEqual(self.f.credential.token, OLD)       # still there for the next start

    def test_lost_rotate_response_probes_old_credential_once_then_requires_reconnect(self):
        self.seed()
        self.heartbeat(5, lifetime=13 * 86400)
        self.f.requests[-1][3](Reply())
        self.assertEqual(self.session.connection.state, ConnectionState.LOST)
        self.assertTrue(self.f.credential.rotation_pending)
        self.f.advance(5)
        self.assertEqual(self.f.requests[-1][0::2][:2], ["heartbeat", OLD])
        self.reply("heartbeat", 401, {"error": "unauthorized", "reason": "revoked"})
        self.assertIsNone(self.f.credential)
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)
        self.assertEqual([r[0] for r in self.f.requests].count("credential/rotate"), 1)

    def test_restart_with_rotation_intent_checks_old_token_before_retry(self):
        self.seed(version="0.1.0", pending=True)
        self.assertEqual(self.f.requests[-1][0], "heartbeat")
        self.heartbeat(5, lifetime=13 * 86400)
        self.assertFalse(self.f.credential.rotation_pending)
        for _ in range(12):
            self.f.advance(5)
            self.heartbeat(5, lifetime=13 * 86400)
        self.assertEqual(self.f.requests[-1][0], "credential/rotate")

    def test_rotation_never_attempted_if_intent_cannot_be_saved(self):
        self.seed(version="0.1.0")
        self.f.fail_writes = True
        self.heartbeat(lifetime=13 * 86400)
        self.assertFalse(self.session.has_current_authorization)
        self.assertEqual([r[0] for r in self.f.requests], ["heartbeat"])

    def test_a_renewed_key_that_can_not_be_saved_leaves_the_old_one_at_work(self):
        self.seed(version="0.1.0")
        self.heartbeat(5, lifetime=13 * 86400)
        self.f.fail_writes = True
        self.reply("credential/rotate", 200, {"deviceId": ID, "deviceCredential": NEW,
                                               "credentialExpiresAt": stamp(TIME + 90 * 86400)})
        self.assertEqual(self.session.connection.state, ConnectionState.LOST)
        self.assertFalse(self.session.has_current_authorization)
        self.assertEqual(self.f.credential.token, OLD)
        self.assertTrue(self.f.credential.rotation_pending)
        self.f.fail_writes = False
        self.f.advance(10)
        self.assertEqual(self.f.requests[-1][0::2][:2], ["heartbeat", OLD])
        self.heartbeat(60, lifetime=13 * 86400)
        self.assertEqual(self.session.connection.state, ConnectionState.CONNECTED)
        self.assertEqual([r[0] for r in self.f.requests].count("credential/rotate"), 1)   # not again at once
        self.f.advance(60)
        for _ in range(60):
            self.heartbeat(60, lifetime=13 * 86400)
            if self.f.requests[-1][0] == "credential/rotate":
                break
            self.f.advance(60)
        self.assertEqual([r[0] for r in self.f.requests].count("credential/rotate"), 2)


class ProtocolTests(unittest.TestCase):
    def test_http_and_schema_guard(self):
        self.assertEqual(wire("heartbeat", 307, {}).error, "protocol_error")
        self.assertEqual(wire("heartbeat", 200, {}).error, "protocol_error")
        self.assertEqual(wire("heartbeat", 200, {}, {"x-sharever-contract": "1"}).error, "protocol_error")
        self.assertEqual(wire("heartbeat", 401, {}).error, "unauthorized")
        self.assertEqual(decode_reply("heartbeat", 401, {}, b"", TIME).error, "connection_lost")
        self.assertEqual(wire("heartbeat", 429, {}, {"retry-after": "65"}).retry_after, 65)
        self.assertEqual(wire("heartbeat", 503, {}).error, "connection_lost")
        redeemed = {"deviceId": ID, "deviceCredential": OLD, "credentialExpiresAt": stamp(TIME)}
        self.assertEqual(wire("pair/redeem", 200, redeemed).error, "protocol_error")
        self.assertEqual(wire("credential/rotate", 200, redeemed).error, "")

    def test_signed_in_request_shape_matches_snapshot(self):
        data = {"contract": 2, "agentVersion": "0.2.0", "reported": {"capabilities": {"contractMinor": 2}}}
        self.assertEqual(validate("Heartbeat", data), data)


KEY, NEXT_FILE = "device-v2.dpapi", "device-v2.next.dpapi"


class Shifted:
    """Stands in for DPAPI on any system; ``broken``: Windows can't open records made before."""

    broken = False

    def protect(self, value):
        return b"sealed:" + bytes(byte ^ 0x5A for byte in value)

    def unprotect(self, value):
        if self.broken or not value.startswith(b"sealed:"):
            raise CredentialStorageError
        return bytes(byte ^ 0x5A for byte in value[7:])


class KeyFileTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "device-v2.dpapi"
        self.windows = Shifted()
        self.store = CredentialStore(self.path, self.windows)
        self.key = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, "0.2.0")
        self.new = replace(self.key, token=NEW)

    def names(self):
        return sorted(item.name for item in self.path.parent.iterdir())

    def held(self, *names, read=True):
        """Another program has these files open: they can't be replaced or deleted, nor read without ``read``."""
        paths = {self.path.parent / name for name in names}
        replaces, unlinks, opens = CredentialStore._replace, Path.unlink, Path.open

        def replace_(path, sealed):
            if path in paths:
                raise CredentialStorageError
            replaces(path, sealed)

        def unlink(path, *args, **kwargs):
            if path in paths and path.exists():
                raise PermissionError
            unlinks(path, *args, **kwargs)

        def open_(path, *args, **kwargs):
            if path in paths and not read:
                raise PermissionError
            return opens(path, *args, **kwargs)

        held = contextlib.ExitStack()
        held.enter_context(mock.patch.object(CredentialStore, "_replace", staticmethod(replace_)))
        held.enter_context(mock.patch.object(Path, "unlink", unlink))
        held.enter_context(mock.patch.object(Path, "open", open_))
        return held

    def again(self):
        """The store as the next start makes it."""
        return CredentialStore(self.path, self.windows)

    def test_asking_whether_a_key_can_be_saved_never_touches_the_one_there(self):
        self.assertTrue(self.store.can_save())
        self.assertEqual(self.names(), [])
        self.store.save(self.key)
        before = self.path.read_bytes()
        self.assertTrue(self.store.can_save())
        self.path.write_bytes(b"damaged")
        self.assertTrue(self.store.can_save())
        self.assertEqual(self.path.read_bytes(), b"damaged")
        self.path.write_bytes(before)
        with self.held(KEY, read=False):      # it may be this PC's only key: wait, don't make another account
            self.assertFalse(self.store.can_save())
            with self.assertRaises(CredentialBusyError):
                self.store.load()
        with mock.patch.object(self.windows, "protect", return_value=b""):
            self.assertFalse(self.store.can_save())
        with mock.patch.object(CredentialStore, "_replace", side_effect=CredentialStorageError):   # a full disk
            self.assertFalse(self.store.can_save())
        self.assertEqual((self.path.read_bytes(), self.names()), (before, [KEY]))

    def test_a_replaced_key_is_kept_byte_for_byte_also_when_it_does_not_open(self):
        self.store.save(self.key)
        before = self.path.read_bytes()
        self.windows.broken = True
        self.store.save(self.new, keep=OLD_KEY)
        self.windows.broken = False
        self.assertEqual(self.names(), [KEY, "device-v2.old.dpapi"])
        self.assertEqual((self.path.parent / "device-v2.old.dpapi").read_bytes(), before)
        self.assertEqual((self.store.load(), self.store.kept(OLD_KEY)), (self.new, self.key))
        self.assertTrue(self.store.forget(OLD_KEY))
        self.assertEqual((self.names(), self.store.kept(OLD_KEY)), ([KEY], None))

    def test_a_record_that_says_no_key_is_not_worth_keeping(self):
        self.store.save(None)
        self.store.save(self.key, keep=OLD_KEY)
        self.assertEqual(self.names(), [KEY])

    def test_a_new_key_is_safe_at_once_while_another_program_holds_the_old_ones_file(self):
        for read in (True, False):
            with self.subTest(read=read):
                self.store.save(self.key)
                before = self.path.read_bytes()
                with self.held(KEY, read=read):
                    self.store.save(self.new, keep=OLD_KEY)
                    self.store.save(replace(self.new, rotation_pending=True))   # saved again meanwhile
                    self.assertEqual(self.again().load().token, NEW)            # Connect was started again
                    self.assertEqual((self.path.read_bytes() if read else before), before)
                self.assertIn(NEXT_FILE, self.names())
                self.assertEqual(self.again().load().token, NEW)                # it is free: everything in place
                self.assertEqual(self.names(), [KEY, "device-v2.old.dpapi"])
                self.assertEqual((self.again().load().token, self.store.kept(OLD_KEY)), (NEW, self.key))
                self.store.clear(old=True)
                self.assertEqual((self.names(), self.again().load()), ([KEY], None))

    def test_signing_out_holds_also_while_another_program_holds_the_file(self):
        self.store.save(self.key)
        with self.held(KEY, read=False):
            self.store.clear(old=True)
            self.assertIsNone(self.again().load())
        self.assertIsNone(self.again().load())
        self.assertEqual(self.names(), [KEY])
        self.assertIsNone(self.store._read(self.path)[0])

    def test_what_can_not_be_removed_says_so_and_nothing_older_comes_back(self):
        self.store.save(self.key)
        self.store.save(self.new, keep=OLD_KEY)
        with self.held("device-v2.old.dpapi"), self.assertRaises(CredentialStorageError):
            self.store.clear(old=True)
        self.assertIsNone(self.again().load())
        self.store.clear(old=True)
        self.assertEqual(self.names(), [KEY])
        self.store.save(self.key)
        with mock.patch.object(CredentialStore, "_replace", side_effect=CredentialStorageError):   # a full disk
            self.store.clear()
        self.assertEqual((self.names(), self.again().load()), ([], None))

    def test_the_key_before_a_waiting_one_is_the_one_still_in_its_file(self):
        self.store.save(self.key)
        with self.held(KEY):
            self.store.save(self.new, keep=BEFORE)
            self.assertEqual(self.store.kept(BEFORE), self.key)
            self.assertTrue(self.store.forget(BEFORE))      # the new one was used
            self.assertIsNone(self.store.kept(BEFORE))
        self.assertEqual(self.again().load(), self.new)
        self.assertEqual(self.names(), [KEY])

    def test_a_key_put_aside_that_is_held_is_not_the_same_as_none(self):
        self.store.save(self.key)
        self.store.save(self.new, keep=BEFORE)
        with self.held("device-v2.before.dpapi", read=False), self.assertRaises(CredentialBusyError):
            self.store.kept(BEFORE)
        self.assertEqual(self.store.kept(BEFORE), self.key)

    def test_a_stop_right_after_the_change_does_not_put_the_new_key_aside(self):
        self.store.save(self.key)
        with mock.patch.object(Path, "unlink", side_effect=PermissionError):   # everything but the last step
            self.store.save(self.new, keep=OLD_KEY)
        self.assertEqual(self.names(), [KEY, NEXT_FILE, "device-v2.old.dpapi"])
        self.assertEqual(self.again().load(), self.new)
        self.assertEqual(self.store.kept(OLD_KEY), self.key)
        self.assertEqual(self.names(), [KEY, "device-v2.old.dpapi"])

    def test_a_renewed_key_whose_waiting_file_stays_leaves_the_one_before_alone(self):
        self.store.save(self.key)
        with mock.patch.object(Path, "unlink", side_effect=PermissionError):
            self.store.save(self.new, keep=BEFORE)           # a scanner looks at the file that was just made
            self.assertEqual(self.store.kept(BEFORE), self.key)
            self.store.save(replace(self.new, rotation_pending=True))
            self.assertEqual(self.store.kept(BEFORE), self.key)
        self.assertEqual((self.again().load().token, self.store.kept(BEFORE)), (NEW, self.key))

    def test_a_signed_out_key_is_not_put_aside_by_the_next_sign_in(self):
        self.store.save(self.key)
        with self.held(KEY):
            self.store.clear(old=True)
        self.store.save(self.new, keep=OLD_KEY)
        self.assertEqual((self.again().load(), self.names()), (self.new, [KEY]))

    def test_a_waiting_key_that_does_not_open_is_never_lost(self):
        waiting = self.path.parent / NEXT_FILE
        with self.subTest("it is the only one"):
            waiting.write_bytes(b"only one")
            with self.assertRaises(CredentialStorageError):
                self.store.load()
            self.store.save(self.new, keep=OLD_KEY)
            self.assertEqual((self.path.parent / "device-v2.old.dpapi").read_bytes(), b"only one")
            self.assertEqual((self.again().load(), self.names()), (self.new, [KEY, "device-v2.old.dpapi"]))
        with self.subTest("beside one that opens"):
            waiting.write_bytes(b"damaged")
            self.assertEqual(self.again().load(), self.new)
            self.store.save(self.key, keep=OLD_KEY)
            self.assertEqual((self.path.parent / "device-v2.old.dpapi").read_bytes(), b"damaged")
            self.assertEqual((self.again().load(), self.store.kept(BEFORE)), (self.key, self.new))


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class WindowsCredentialTests(unittest.TestCase):
    def test_a_file_another_program_holds_costs_no_key(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        path = folder / KEY
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = ctypes.c_void_p
        key = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, "0.2.0")
        new = replace(key, token=NEW)
        for share, readable in ((0, False), (1, True)):       # nothing shared, then only reading
            with self.subTest(share=share):
                store = CredentialStore(path)
                store.save(key)
                before = path.read_bytes()
                held = kernel.CreateFileW(str(path), 0x80000000, share, None, 3, 0, None)
                self.assertNotEqual(held, ctypes.c_void_p(-1).value)
                try:
                    self.assertEqual(store.can_save(), readable)
                    if readable:
                        self.assertEqual(store.load(), key)
                    else:
                        with self.assertRaises(CredentialBusyError):
                            store.load()
                    store.save(new, keep=OLD_KEY)
                    self.assertEqual(CredentialStore(path).load(), new)
                finally:
                    kernel.CloseHandle(ctypes.c_void_p(held))
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual((CredentialStore(path).load(), store.kept(OLD_KEY)), (new, key))
                self.assertEqual(sorted(item.name for item in folder.iterdir()), [KEY, "device-v2.old.dpapi"])
                store.clear(old=True)
                self.assertEqual([item.name for item in folder.iterdir()], [KEY])

    def test_dpapi_round_trip_replace_and_reject_plaintext(self):
        folder = self.enterContext(TemporaryDirectory())
        path = Path(folder) / "device-v2.dpapi"
        store = CredentialStore(path)
        original = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, "0.2.0")
        store.save(original)
        self.assertNotIn(OLD.encode(), path.read_bytes())
        self.assertEqual(store.load(), original)
        rotated = replace(original, token=NEW)
        store.save(rotated)
        self.assertEqual(store.load(), rotated)
        self.assertNotIn(NEW.encode(), path.read_bytes())
        store.save(None)
        self.assertIsNone(store.load())
        path.write_text(json.dumps({"token": OLD}), encoding="utf-8")
        with self.assertRaises(CredentialStorageError):
            store.load()


class WindowsConnectionUiTests(unittest.TestCase):
    def test_settings_displays_live_connection_states_and_cancel(self):
        from PySide6.QtWidgets import QApplication, QLabel, QPushButton

        from sharever_connect.components import apply_theme
        from sharever_connect.local import Diagnostics, PreferencesStore
        from sharever_connect.window import MainWindow

        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        folder = Path(self.enterContext(TemporaryDirectory()))
        log = Diagnostics(folder / "events.jsonl")
        self.addCleanup(log.close)
        fixture = Fixture()
        session = fixture.session()
        window = MainWindow(PreferencesStore(folder / "preferences.json"), log, device_session=session)
        self.addCleanup(window.tray.hide)
        self.addCleanup(window.hide)
        window.show()
        window.open_view(3)
        app.processEvents()
        settings = window.views[3]
        settings.groups["Account and PCs"].set_expanded(True, animate=False)
        status = window.views[0].connection.text   # the link's state: Home's header pill (Mossort plan)
        code = next(item for item in settings.findChildren(QLabel) if item.accessibleName() == "Pairing code")
        buttons = settings.findChildren(QPushButton)
        self.assertEqual(status.text(), "Not signed in")
        next(item for item in buttons if item.text() == "Sign in").click()
        fixture.requests[-1][3](wire("pair/start", 200, {
            "pairingId": PAIR_ID, "userCode": "ABCD-2345", "expiresAt": stamp(TIME + 600),
            "pollIntervalSec": 5,
        }))
        self.assertEqual(status.text(), "Waiting for approval")
        self.assertEqual(code.text(), "ABCD-2345")
        next(item for item in buttons if item.text() == "Cancel" and item.isVisible()).click()
        self.assertEqual(status.text(), "Not signed in")
        self.assertEqual(code.text(), "")
        self.assertIsNone(fixture.timer)
