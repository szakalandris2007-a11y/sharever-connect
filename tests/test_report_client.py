"""In-app reports for the release: the reports/* client against a fake sharever.app, and the window turning them
on only when the reports/role probe says the release is published. Nothing real is ever called."""

import base64
import io
import json
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import report_client, reports
from sharever_connect.report_client import ReportsClient, ReportsUnavailable, upload_url_ok
from sharever_connect.server_features import ServerFeatures

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
UPLOAD = "https://abcdefgh.supabase.co/storage/v1/object/upload/sign/report-images/u/1?token=t"
LOVABLE = UPLOAD.replace("abcdefgh.supabase.co", "c--11111111-1111-4111-8111-111111111111-prod.lovable.cloud")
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
            ReportsClient(site, put=site.put).upload(PNG)
        self.assertEqual(site.puts, [])
        for bad in ("http://a.supabase.co/storage/v1/object/upload/sign/report-images/x",
                    "https://a.supabase.co/storage/v1/object/upload/sign/other-bucket/x",
                    "https://a.supabase.co/storage/v1/object/upload/sign/report-images/../x",
                    "https://lovable.cloud.evil.example.com/storage/v1/object/upload/sign/report-images/x",
                    "https://evillovable.cloud/storage/v1/object/upload/sign/report-images/x"):
            self.assertFalse(upload_url_ok(bad), bad)
        self.assertTrue(upload_url_ok(UPLOAD))
        self.assertTrue(upload_url_ok(LOVABLE), "the website's storage has had this name since December 2026")

    def test_a_picture_that_cannot_go_never_holds_the_words_back(self):
        """26 Dec: a friend's report with a picture never arrived, and the words stayed behind with it."""
        site = FakeSite()

        def refused(url, data, headers):
            raise urllib.error.HTTPError(url, 400, "refused", {}, io.BytesIO(b""))
        with tempfile.TemporaryDirectory() as folder:
            model = reports.Reports(reports.ReportStore(Path(folder) / "r.json"), ReportsClient(site, put=refused),
                                    names=set())
            draft = reports.Draft(text="S05")
            draft.add_image(PNG)
            entry, words = model.send(draft)
        self.assertEqual((entry.status, entry.pictures, words), ("sent", 0, "Sent, but without the picture."))
        self.assertEqual(site.calls[-1][0], "reports/create")
        self.assertEqual(site.calls[-1][1]["uploads"], [])

    def test_a_picture_that_broke_off_is_sent_once_more(self):
        """A long upload beside a game: one break is no reason to send the report without its picture."""
        site, tries, waited = FakeSite(), [], []

        def breaks(url, data, headers):
            tries.append(data)
            if len(tries) == 1:
                raise ConnectionResetError("gone")
        client = ReportsClient(site, put=breaks, wait=waited.append)
        self.assertEqual(client.upload(PNG), "11111111-1111-4111-8111-111111111111")
        self.assertEqual((tries, len(waited)), ([PNG, PNG], 1))
        self.assertEqual([c[0] for c in site.calls], ["reports/upload-url"] * 2, "with an address of its own")

    def test_a_refused_picture_is_not_sent_again(self):
        site, tries = FakeSite(), []

        def refused(url, data, headers):
            tries.append(data)
            raise urllib.error.HTTPError(url, 403, "refused", {}, io.BytesIO(b""))
        with self.assertRaises(ReportsUnavailable):
            ReportsClient(site, put=refused, wait=self.fail).upload(PNG)
        self.assertEqual(len(tries), 1)

    def test_a_report_refused_with_its_pictures_goes_without_them(self):
        site = FakeSite()
        real, bodies = site.opener, []

        def picky(request, timeout):
            if request.full_url.endswith("reports/create"):
                bodies.append(json.loads(request.data))
                if bodies[-1]["uploads"]:
                    raise urllib.error.HTTPError(request.full_url, 400, "no", {}, io.BytesIO(b'{"error":"invalid_request"}'))
            return real(request, timeout)
        site.opener = picky
        sent = body(images=(PNG,))
        self.assertEqual(ReportsClient(site, put=site.put, wait=lambda _s: None).send(sent), REPORT)
        self.assertEqual([len(b["uploads"]) for b in bodies], [1, 0])
        self.assertEqual(len({b["clientReportId"] for b in bodies}), 1, "one report, never two")
        self.assertEqual(sent["left_out"], 1)

    def test_a_report_with_no_answer_is_asked_again_as_the_same_one(self):
        site = FakeSite()
        real, bodies = site.opener, []

        def slow(request, timeout):
            if request.full_url.endswith("reports/create"):
                bodies.append((json.loads(request.data), timeout))
                if len(bodies) == 1:
                    raise TimeoutError
            return real(request, timeout)
        site.opener = slow
        self.assertEqual(ReportsClient(site, put=site.put, wait=lambda _s: None).send(body()), REPORT)
        self.assertEqual(bodies[0][0], bodies[1][0])
        self.assertGreaterEqual(bodies[0][1], 60, "sharever.app reads the pictures again before it answers")

    def test_the_storage_gets_connects_name_and_a_refusal_is_logged_with_its_code(self):
        """26 Dec, the first real picture after the address was right: 403. A guard before the storage refuses
        Python's own name. Through the real request, against a storage of our own that does the same."""
        got = []

        class Storage(BaseHTTPRequestHandler):
            def answer(self):
                sent = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                got.append((self.command, sent, {name.lower(): value for name, value in self.headers.items()}))
                guarded = self.headers.get("User-Agent", "").startswith("Python-urllib") or "guarded" in self.path
                reply = b"error code: 1010" if guarded else \
                    b'{"statusCode":"400","error":"InvalidSignature","message":"/u/1"}' if "old" in self.path else PNG
                self.send_response(403 if guarded else 400 if "old" in self.path else 200)
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            do_PUT = do_GET = answer   # noqa: N815

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Storage)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        site = FakeSite(upload_url=f"http://127.0.0.1:{server.server_port}/u/1?token=secret")
        with patch.object(report_client, "upload_url_ok", return_value=True), \
                patch.object(report_client, "picture_url_ok", return_value=True):
            self.assertEqual(ReportsClient(site).upload(PNG), "11111111-1111-4111-8111-111111111111")
            self.assertEqual(ReportsClient.fetch_picture(site.upload_url), PNG)
            self.assertEqual([(how, sent) for how, sent, _ in got], [("PUT", PNG), ("GET", b"")])
            for _how, _sent, headers in got:
                self.assertEqual(headers["user-agent"], "ShareverConnect")
                self.assertNotIn("authorization", headers)
            for path, code in (("guarded", "403 1010"), ("old", "400 InvalidSignature")):
                site.upload_url = f"http://127.0.0.1:{server.server_port}/{path}?token=secret"
                with self.assertLogs("sharever_connect.report_client", "WARNING") as said, \
                        self.assertRaises(ReportsUnavailable):
                    ReportsClient(site).upload(PNG)
                self.assertEqual(said.records[0].getMessage(),
                                 f"A report picture couldn't be uploaded (HTTPError {code})")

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

    def test_through_reports_a_failure_says_the_reason(self):
        site = FakeSite()

        def offline(request, timeout):
            raise urllib.error.URLError("offline")
        site.opener = offline
        with tempfile.TemporaryDirectory() as folder:
            model = reports.Reports(reports.ReportStore(Path(folder) / "r.json"),
                                    ReportsClient(site, put=site.put, wait=lambda _seconds: None), names=set())
            draft = reports.Draft(text="Join broke")
            draft.add_image(PNG)
            entry, error = model.send(draft)
            self.assertIsNone(entry)
            self.assertIn("internet connection", error)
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
