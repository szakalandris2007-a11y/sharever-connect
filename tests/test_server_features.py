"""The reports/mods/INI-override release on sharever.app (server batch, 20 Dec) and the owner-only edits that
went live with it: one probe per start, 404 quietly means "not yet", and nothing sends override fields before
a yes (the live schema refuses them, which would break world creation)."""

import unittest

from sharever_connect import parity, server_features
from sharever_connect.account_calls import removed
from sharever_connect.server_features import ServerFeatures
from sharever_connect.views.create_world import request_body
from tests.test_social import client


class ProbeTests(unittest.TestCase):
    def test_404_is_no_200_role_is_yes_anything_else_unknown(self):
        social, opener = client({"reports/role": (404, {})})
        self.assertEqual(social.probe_features(), ("no", None))
        self.assertEqual(opener.requests, [("reports/role", {}, "Device device-token")])
        self.assertEqual(client({"reports/role": {"role": "admin"}})[0].probe_features(), ("yes", "admin"))
        self.assertEqual(client({"reports/role": {"role": "player"}})[0].probe_features(), ("yes", "player"))
        self.assertEqual(client({"reports/role": (503, {})})[0].probe_features(), ("unknown", None))
        self.assertEqual(client({"reports/role": OSError()})[0].probe_features(), ("unknown", None))
        self.assertEqual(client({"reports/role": {"role": "boss"}})[0].probe_features(), ("unknown", None))
        # Not connected yet: nothing is asked, and nothing is concluded (build15 cached it as unknown).
        social, opener = client({}, token=None)
        self.assertEqual(social.probe_features(), (None, None))
        self.assertEqual(opener.requests, [])


class RealHttpProbeTests(unittest.TestCase):
    """The probe over real HTTP against sharever.app's exact reply (server side, 21 Dec): POST
    /api/public/connect/v1/reports/role, "Authorization: Device shvd_<64 hex>", body {}; 200 is exactly
    {"role":"admin"} with no wrapper."""

    def serve(self, status, body, content_type="application/json"):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                seen.append((self.command, self.path, self.headers.get("Authorization"),
                             self.headers.get("Content-Type"), self.rfile.read(length)))
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        from sharever_connect.social import SocialClient
        token = "shvd_" + "ab" * 32
        return SocialClient(f"http://127.0.0.1:{server.server_port}", lambda: token), seen, token

    def test_the_live_200_reply_means_published_and_admin(self):
        social, seen, token = self.serve(200, b'{"role":"admin"}')
        features = ServerFeatures(social.probe_features)
        with self.assertLogs("sharever_connect", "INFO") as logs:
            self.assertEqual(features.check(), "yes")
        self.assertTrue(features.available)
        self.assertTrue(features.admin)
        self.assertEqual(seen, [("POST", "/api/public/connect/v1/reports/role", f"Device {token}",
                                 "application/json", b"{}")])
        self.assertNotIn(token, "\n".join(logs.output))

    def test_a_refusal_or_a_web_page_logs_its_status_and_a_short_hint_never_the_token(self):
        cases = [(401, b'{"error":"unauthorized","reason":"expired"}', "401 unauthorized expired"),
                 (500, b'{"error":"server_error"}', "500 server_error"),
                 (500, b'{"error":"server_error","step":"role","code":"PGRST202"}',
                  "500 server_error step=role code=PGRST202"),
                 (200, b"<!DOCTYPE html><html><head><title>Sharever</title>" + b"x" * 300, "200 without a role")]
        for status, body, expected in cases:
            social, _seen, token = self.serve(status, body, "text/html" if body.startswith(b"<") else "application/json")
            with self.assertLogs("sharever_connect", "INFO") as logs:
                self.assertEqual(social.probe_features(), ("unknown", None))
            text = "\n".join(logs.output)
            self.assertIn(expected, text)
            self.assertNotIn(token, text)
            self.assertNotIn("x" * 61, text, "at most 60 characters of a page")


class FeaturesTests(unittest.TestCase):
    def test_a_yes_and_a_no_are_kept_for_the_session_an_unknown_is_asked_again_later(self):
        answers, now = [("unknown", None), ("yes", "admin")], [0.0]
        features = ServerFeatures(lambda: answers.pop(0), clock=lambda: now[0])
        self.assertEqual(features.check(), "unknown")
        self.assertEqual(features.check(), "unknown", "not again straight away")
        now[0] = server_features.RETRY_S + 1
        self.assertEqual(features.check(), "yes")
        self.assertTrue(features.admin)
        self.assertEqual(features.check(), "yes")
        self.assertEqual(answers, [])
        no = ServerFeatures(lambda: ("no", None))
        self.assertEqual(no.check(), "no")
        no.probe = lambda: self.fail("a no waits for the next start")
        self.assertEqual(no.check(), "no")
        self.assertFalse(no.admin)

    def test_before_the_link_is_up_it_asks_again_at_once(self):
        answers = [(None, None), ("yes", "player")]
        features = ServerFeatures(lambda: answers.pop(0), clock=lambda: 0.0)
        self.assertIsNone(features.check())
        self.assertIsNone(features.state, "nothing was asked: no 15-minute wait")
        self.assertEqual(features.check(), "yes")
        self.assertTrue(features.available)

    def test_a_later_yes_reaches_the_window(self):
        from PySide6.QtWidgets import QApplication
        from sharever_connect.social_qt import SocialModel
        app = QApplication.instance() or QApplication([])
        answers = [(None, None), ("yes", "player")]

        class Client:
            def probe_features(self):
                return answers.pop(0)

        model = SocialModel(Client(), None)
        self.addCleanup(model.close)
        told = []
        model.features_known.connect(told.append)
        model._submit = lambda work, callback: (callback(work(), None), True)[1]
        model.check_features(lambda _features: None)
        self.assertEqual(told, [], "not connected: nothing to tell")
        model.check_features(lambda _features: None)
        self.assertEqual(told, [model.features])
        model.check_features(lambda _features: None)
        self.assertEqual(len(told), 1, "told once")
        app.processEvents()

    def test_override_fields_go_out_only_after_a_yes(self):
        body = {"worldId": "w", "expectedRevision": 3, "iniOverrides": "[X]\nA=1", "gameIniOverrides": ""}
        for state in (None, "no", "unknown"):
            features = ServerFeatures(lambda: ("no", None))
            features.state = state
            self.assertEqual(features.outgoing(body), {"worldId": "w", "expectedRevision": 3})
        features.state = "yes"
        self.assertEqual(features.outgoing(body), body)

    def test_create_and_update_bodies_carry_no_override_fields_today(self):
        from sharever_connect.views.create_world import Draft
        self.assertFalse(set(request_body(Draft())) & set(server_features.OVERRIDE_FIELDS))

    def test_the_override_fields_match_the_live_schema_and_nothing_else_slips_through(self):
        # Live since the 20 Dec release (contract.ts ParityIni, 200,000 characters each); still sent only once the
        # features probe said yes (test_override_fields_go_out_only_after_a_yes).
        for path in ("worlds/create", "worlds/update"):
            schema = parity.V28[path][0]
            self.assertFalse(schema["additionalProperties"], "anything else is refused before sending")
            for field in server_features.OVERRIDE_FIELDS:
                self.assertEqual(schema["properties"][field], {"type": "string", "maxLength": 200000})
        for field in server_features.OVERRIDE_FIELDS:
            self.assertEqual(parity.EDITABLE_WORLD["properties"][field]["maxLength"], 200000)


class LiveRuleTests(unittest.TestCase):
    def test_a_soft_removed_pc_is_never_listed(self):
        self.assertTrue(removed({"deviceId": "d", "revoked": True}))
        self.assertTrue(removed({"deviceId": "d", "removedAt": "2026-12-20T20:00:00Z"}))
        self.assertTrue(removed({"deviceId": "d", "removed": True}))
        self.assertFalse(removed({"deviceId": "d", "revoked": False, "removedAt": None}))

    def test_an_admin_sees_owner_only_settings_and_a_forbidden_save_says_so(self):
        from sharever_connect.views import world_mods, world_settings
        self.assertEqual(world_settings.READ_ONLY, "Only the world’s owner can change its settings.")
        self.assertEqual(world_mods.READ_ONLY, "Only the world’s owner can change its mods.")


if __name__ == "__main__":
    unittest.main()
