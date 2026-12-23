import base64
import hashlib
import json
import os
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from sharever_connect.device_protocol import MINOR, Reply, decode_reply, new_pkce, validate
from sharever_connect.device_session import ConnectionState, DeviceSession
from sharever_connect.device_store import Credential, CredentialStorageError, CredentialStore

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


class Fixture:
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

    def save(self, credential):
        if self.fail_writes:
            raise CredentialStorageError
        self.credential = credential

    def load(self):
        return self.credential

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
        self.assertIn("signed out on sharever.app", self.session.connection.detail)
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
        self.assertIn("extra entry", self.session.connection.detail)
        self.assertIsNone(self.f.credential)

    def test_expired_credential_is_never_sent(self):
        self.f.credential = Credential(ID, OLD, stamp(TIME - 1), SCOPES, "0.2.0")
        self.session.start()
        self.assertEqual(self.f.requests, [])
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)

    def test_revocation_disables_authorization_and_repair_never_sends_old_token(self):
        self.seed()
        self.heartbeat(5)
        self.assertTrue(self.session.has_current_authorization)
        self.f.advance(5)
        self.reply("heartbeat", 401, {"error": "unauthorized"})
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

    def test_lost_rotate_response_probes_old_credential_once_then_requires_reconnect(self):
        self.seed()
        self.heartbeat(5, lifetime=13 * 86400)
        self.f.requests[-1][3](Reply())
        self.assertEqual(self.session.connection.state, ConnectionState.LOST)
        self.assertTrue(self.f.credential.rotation_pending)
        self.f.advance(5)
        self.assertEqual(self.f.requests[-1][0::2][:2], ["heartbeat", OLD])
        self.reply("heartbeat", 401, {"error": "unauthorized"})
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

    def test_invalid_or_unwritable_rotation_result_requires_reconnect(self):
        self.seed(version="0.1.0")
        self.heartbeat(5, lifetime=13 * 86400)
        self.f.fail_writes = True
        self.reply("credential/rotate", 200, {"deviceId": ID, "deviceCredential": NEW,
                                               "credentialExpiresAt": stamp(TIME + 90 * 86400)})
        self.assertEqual(self.session.connection.state, ConnectionState.RECONNECT)
        self.assertFalse(self.session.has_current_authorization)
        self.assertEqual(self.f.credential.token, OLD)
        self.assertTrue(self.f.credential.rotation_pending)


class ProtocolTests(unittest.TestCase):
    def test_http_and_schema_guard(self):
        self.assertEqual(wire("heartbeat", 307, {}).error, "protocol_error")
        self.assertEqual(wire("heartbeat", 200, {}).error, "protocol_error")
        self.assertEqual(wire("heartbeat", 200, {}, {"x-sharever-contract": "1"}).error, "protocol_error")
        self.assertEqual(decode_reply("heartbeat", 401, {}, b"", TIME).error, "unauthorized")
        self.assertEqual(wire("heartbeat", 429, {}, {"retry-after": "65"}).retry_after, 65)
        self.assertEqual(wire("heartbeat", 503, {}).error, "connection_lost")
        redeemed = {"deviceId": ID, "deviceCredential": OLD, "credentialExpiresAt": stamp(TIME)}
        self.assertEqual(wire("pair/redeem", 200, redeemed).error, "protocol_error")
        self.assertEqual(wire("credential/rotate", 200, redeemed).error, "")

    def test_signed_in_request_shape_matches_snapshot(self):
        data = {"contract": 2, "agentVersion": "0.2.0", "reported": {"capabilities": {"contractMinor": 2}}}
        self.assertEqual(validate("Heartbeat", data), data)


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class WindowsCredentialTests(unittest.TestCase):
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
