"""In-app reports for the release: the reports/* client against a fake sharever.app, and the window turning them
on only when the reports/role probe says the release is published. Nothing real is ever called."""

import base64
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import reports
from sharever_connect.report_client import ReportsClient, ReportsUnavailable, upload_url_ok
from sharever_connect.server_features import ServerFeatures

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
UPLOAD = "https://abcdefgh.supabase.co/storage/v1/object/upload/sign/report-images/u/1?token=t"
REPORT = "0f8fad5b-d9cb-469f-a165-70867728950e"


class Response(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeSite:
    """sharever.app's reports/* as the server code answers them."""

    def __init__(self, role="player", upload_url=UPLOAD):
        self.calls, self.puts = [], []
        self.role, self.upload_url = role, upload_url
        self.base = "https://sharever.app/api/public/connect/v1/"
        self.timeout = 5

    def token(self):
        return "device-token"

    def opener(self, request, timeout):
        path = request.full_url[len(self.base):]
        body = json.loads(request.data)
        self.calls.append((path, body, dict(request.header_items())))
        if path == "reports/upload-url":
            reply = {"uploadId": "11111111-1111-4111-8111-111111111111", "url": self.upload_url,
                     "headers": {"Content-Type": body["contentType"]}, "expiresAt": "2026-12-21T00:00:00Z"}
        elif path == "reports/create":
            reply = {"reportId": REPORT, "createdAt": "2026-12-20T23:00:00Z", "status": "new"}
        elif path == "reports/mine":
            reply = {"reports": [{"reportId": REPORT, "createdAt": "2026-12-20T23:00:00Z", "title": "Join broke",
                                  "status": "seen", "pictures": 1, "hasDiagnostics": True, "replies": []}],
                     "next": None}
        elif path == "reports/role":
            reply = {"role": self.role}
        elif path == "reports/admin-list":
            if self.role != "admin":
                raise urllib.error.HTTPError(request.full_url, 403, "forbidden", {}, io.BytesIO(b'{"error":"forbidden"}'))
            reply = {"reports": [], "next": None}
        else:
            raise urllib.error.HTTPError(request.full_url, 404, "nope", {}, io.BytesIO(b"{}"))
        return Response(json.dumps(reply).encode())

    def put(self, url, data, headers):
        self.puts.append((url, data, headers))


def body(images=(PNG,)):
    return {"text": "Join broke", "expected": "", "appVersion": "0.4.9", "diagnostics": "checks ok",
            "images": [base64.b64encode(i).decode() for i in images]}


class ClientTests(unittest.TestCase):
    def test_send_uploads_each_picture_without_the_device_credential_then_creates(self):
        site = FakeSite()
        client = ReportsClient(site, put=site.put)
        self.assertEqual(client.send(body()), REPORT)
        self.assertEqual([c[0] for c in site.calls], ["reports/upload-url", "reports/create"])
        url, data, headers = site.puts[0]
        self.assertEqual((url, data), (UPLOAD, PNG))
        self.assertNotIn("authorization", {k.lower() for k in headers})
        create = site.calls[1][1]
        self.assertEqual(create["uploads"], ["11111111-1111-4111-8111-111111111111"])
        self.assertEqual((create["text"], create["diagnostics"], create["appVersion"]), ("Join broke", "checks ok", "0.4.9"))
        self.assertTrue(create["os"].startswith("Windows"))
        self.assertNotIn("images", create, "pictures never travel in the JSON body")

    def test_a_report_stays_inside_the_servers_size_limit(self):
        site = FakeSite()
        big = dict(body(images=()), text="ő" * 4000, expected="é" * 1000, diagnostics="漢" * 20000)
        ReportsClient(site, put=site.put).send(big)
        create = site.calls[-1][1]
        self.assertLessEqual(len(json.dumps(create).encode("utf-8")), 60 * 1024)
        self.assertEqual(len(create["text"]), 4000, "the words themselves are never cut")

    def test_an_upload_url_on_another_host_is_refused_and_nothing_is_put(self):
        site = FakeSite(upload_url="https://evil.example.com/storage/v1/object/upload/sign/report-images/x")
        with self.assertRaises(ReportsUnavailable):
            ReportsClient(site, put=site.put).send(body())
        self.assertEqual(site.puts, [])
        for bad in ("http://a.supabase.co/storage/v1/object/upload/sign/report-images/x",
                    "https://a.supabase.co/storage/v1/object/upload/sign/other-bucket/x",
                    "https://a.supabase.co/storage/v1/object/upload/sign/report-images/../x"):
            self.assertFalse(upload_url_ok(bad), bad)
        self.assertTrue(upload_url_ok(UPLOAD))

    def test_mine_role_and_everyone(self):
        site = FakeSite()
        features = ServerFeatures(lambda: ("yes", "player"))
        features.check()
        client = ReportsClient(site, features, put=site.put)
        mine = client.mine()
        self.assertEqual(mine[0]["status"], "seen")
        self.assertTrue(reports.entry_ok(mine[0]))
        self.assertEqual(client.role(), "player")
        self.assertNotIn("reports/role", [c[0] for c in site.calls], "the probe's role is used, no second call")
        with self.assertRaises(ReportsUnavailable):
            client.everyone()

    def test_through_reports_a_failure_keeps_the_report_here(self):
        site = FakeSite(upload_url="https://evil.example.com/x")
        with tempfile.TemporaryDirectory() as folder:
            model = reports.Reports(reports.ReportStore(Path(folder) / "r.json"), ReportsClient(site, put=site.put),
                                    names=set())
            draft = reports.Draft(text="Join broke")
            draft.add_image(PNG)
            entry, error = model.send(draft)
            self.assertEqual(entry.status, "saved")
            self.assertIn("saved on this PC", error)
            self.assertFalse(model.is_admin())


class WindowProbeTests(unittest.TestCase):
    """Off until the probe says published; then in-app send and My reports, the admin list only for an admin."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        from tests.test_ui import IDLE, ScreenTests
        screens = ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        with patch.dict("os.environ", {reports.SWITCH: "0"}):
            return screens.make(IDLE)

    @staticmethod
    def offered(window):
        return [a.text() for a in window.more_menu.actions() if a.text() and a.isVisible()]

    def social(self, window, state, role=None):
        features = ServerFeatures(lambda: (state, role))
        features.check()
        site = FakeSite(role=role or "player")
        window.ctx.social = SimpleNamespace(client=site, features=features, available=True,
                                            background=lambda work, done: done(work(), None) or True)
        return features, site

    def test_not_published_keeps_the_copy_dialog(self):
        window = self.window()
        features, _site = self.social(window, "no")
        with patch.dict("os.environ", {reports.SWITCH: "0"}):
            window.features_known(features)
        self.assertIsNone(window.ctx.reports)
        self.assertNotIn("My reports", self.offered(window))
        with patch("sharever_connect.views.welcome.ReportDialog.exec") as old, \
                patch("sharever_connect.views.reports_view.ReportComposer.exec") as new:
            window.report_problem()
        old.assert_called_once()
        new.assert_not_called()

    def test_published_turns_in_app_reports_on_by_itself(self):
        window = self.window()
        features, site = self.social(window, "yes", "player")
        with patch.dict("os.environ", {reports.SWITCH: "0"}):
            window.features_known(features)
        self.assertIsInstance(window.ctx.reports.client, ReportsClient)
        self.assertIn("My reports", self.offered(window))
        self.assertIsNotNone(window.report_run(), "sends off the UI thread")
        self.assertFalse(window.ctx.reports.is_admin())
        with patch("sharever_connect.views.reports_view.ReportComposer.exec") as new:
            window.report_problem()
        new.assert_called_once()

    def test_the_admin_list_only_for_an_admin(self):
        window = self.window()
        features, _site = self.social(window, "yes", "admin")
        with patch.dict("os.environ", {reports.SWITCH: "0"}):
            window.features_known(features)
        self.assertTrue(window.ctx.reports.is_admin())

    def test_the_composer_sends_through_the_background_runner(self):
        from sharever_connect.views.reports_view import ReportComposer
        window = self.window()
        features, site = self.social(window, "yes", "player")
        with patch.dict("os.environ", {reports.SWITCH: "0"}):
            window.features_known(features)
        site.put = lambda *a: None
        window.ctx.reports.client.put = site.put
        composer = ReportComposer(window, window.ctx.reports, lambda: "", window, run=window.report_run())
        self.addCleanup(composer.deleteLater)
        composer.what.setPlainText("Join broke")
        composer.send()
        self.assertEqual(composer.result[0].status, "sent")
        self.assertIn("reports/create", [c[0] for c in site.calls])


if __name__ == "__main__":
    unittest.main()
