"""Reports for the admin, and the owner's replies for the player (21 Dec). Fake clients only: nothing real is called."""

import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import report_client, reports
from sharever_connect.views import admin_reports, reports_view

SIGNED = "https://abc.supabase.co/storage/v1/object/sign/report-images/r1/a.png?token=t"


def png():
    image = QImage(12, 8, QImage.Format.Format_RGB32)
    image.fill(QColor("#3a6ea5"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def summary(report_id="rep_000001", state="new", replies=()):
    return {"reportId": report_id, "createdAt": "2026-12-21T14:22:12Z", "title": "World vanished",
            "status": state, "pictures": 1, "hasDiagnostics": True, "replies": list(replies),
            "reporter": "Uborka"}


class FakeAdmin:
    def __init__(self):
        self.calls = []
        self.states = {"rep_000001": "new"}
        self.replies = {"rep_000001": []}
        self.conflict = False

    def admin_list(self, state=None, cursor=None):
        self.calls.append(("list", state, cursor))
        items = [report_client.admin_entry(summary(rid, s, self.replies[rid])) for rid, s in self.states.items()
                 if state in (None, s)]
        return items, None

    def admin_get(self, report_id):
        self.calls.append(("get", report_id))
        found = report_client.admin_entry(summary(report_id, self.states[report_id], self.replies[report_id]))
        found.update({"text": "Join opened ARK, but my world wasn't there.", "expected": "To see my world",
                      "diagnostics": "check ok", "app_version": "0.4.9", "os": "Windows 11",
                      "picture_urls": [SIGNED]})
        return found

    def fetch_picture(self, url):
        self.calls.append(("picture", url))
        return png()

    def admin_status(self, report_id, state):
        self.calls.append(("status", report_id, state))
        self.states[report_id] = state
        return True

    def admin_reply(self, report_id, text):
        self.calls.append(("reply", report_id, text))
        if self.conflict:
            raise report_client.ReportsUnavailable("conflict")
        self.replies[report_id].append({"at": "2026-12-21T15:00:00Z", "text": text})
        return True


class ClientShapeTests(unittest.TestCase):
    """The admin routes on the wire: exactly the contract's bodies, through post()."""

    class Recorder(report_client.ReportsClient):
        def __init__(self, replies):
            super().__init__(social=None)
            self.sent, self.replies = [], list(replies)

        def post(self, path, body):
            self.sent.append((path, body))
            return self.replies.pop(0)

    def test_list_get_status_reply_bodies(self):
        client = self.Recorder([{"reports": [summary()], "next": "c2"},
                                dict(summary(), text="t", expected="", diagnostics=None, appVersion="0.4.9",
                                     os="Windows 11", pictureUrls=[SIGNED, "https://evil.example/x.png"]),
                                {"ok": True}, {"ok": True}])
        items, following = client.admin_list("new")
        self.assertEqual(following, "c2")
        self.assertEqual((items[0]["state"], items[0]["reporter"]), ("new", "Uborka"))
        found = client.admin_get("rep_000001")
        self.assertEqual(found["picture_urls"], [SIGNED], "only signed report-images URLs")
        self.assertIsNone(found["diagnostics"])
        client.admin_status("rep_000001", "fixed")
        client.admin_reply("rep_000001", "  Fixed in the next build.  ")
        self.assertEqual(client.sent, [("reports/admin-list", {"status": "new"}),
                                       ("reports/admin-get", {"reportId": "rep_000001"}),
                                       ("reports/admin-status", {"reportId": "rep_000001", "status": "fixed"}),
                                       ("reports/admin-reply", {"reportId": "rep_000001",
                                                                "text": "Fixed in the next build."})])
        with self.assertRaises(report_client.ReportsUnavailable):
            client.admin_status("rep_000001", "deleted")
        with self.assertRaises(report_client.ReportsUnavailable):
            client.admin_reply("rep_000001", "x" * 2001)

    def test_a_reporter_is_a_display_name_never_an_object(self):
        raw = dict(summary(), reporter={"displayName": "Uborka", "userId": "u-1", "email": "a@b.c"})
        self.assertEqual(report_client.admin_entry(raw)["reporter"], "Uborka")

    def test_pictures_come_only_from_signed_report_urls(self):
        self.assertFalse(report_client.picture_url_ok("https://abc.supabase.co/storage/v1/object/sign/other/x.png"))
        self.assertFalse(report_client.picture_url_ok("http://abc.supabase.co" + SIGNED[23:]))
        with self.assertRaises(report_client.ReportsUnavailable):
            report_client.ReportsClient.fetch_picture("https://evil.example/x.png", opener=lambda *a, **k: None)

        class Reply:
            def __init__(self, data):
                self.data = data

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self, _n):
                return self.data

        self.assertEqual(report_client.ReportsClient.fetch_picture(SIGNED, opener=lambda *a, **k: Reply(png()))[:4],
                         b"\x89PNG")
        with self.assertRaises(report_client.ReportsUnavailable):
            report_client.ReportsClient.fetch_picture(SIGNED, opener=lambda *a, **k: Reply(b"<html>"))

    def test_http_409_is_a_conflict(self):
        class Social:
            base, timeout = "https://sharever.app/api/public/connect/v1/", 5

            @staticmethod
            def token():
                return "t"

            @staticmethod
            def opener(request, timeout):
                raise urllib.error.HTTPError(request.full_url, 409, "Conflict", {}, None)

        with self.assertRaisesRegex(report_client.ReportsUnavailable, "conflict"):
            report_client.ReportsClient(Social()).post("reports/admin-reply", {})


class AdminViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def view(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        client = FakeAdmin()
        view = admin_reports.AdminReports(host, client, None)
        self.addCleanup(view.deleteLater)
        return view, client

    def test_tabs_list_and_opening_a_new_report_marks_it_seen(self):
        view, client = self.view()
        self.assertEqual([t.text() for t in view.tabs.tabs.values()], ["New", "Seen", "Fixed", "Closed"])
        self.assertEqual(client.calls[0], ("list", "new", None))
        rows = view.rows_box.findChildren(admin_reports.ReportRow)
        self.assertEqual(len(rows), 1)
        self.assertIn("Uborka", rows[0].line.text())
        rows[0].click()
        self.assertEqual(view.pages.currentIndex(), 1)
        detail = view.detail
        self.assertEqual(detail.text.text(), "Join opened ARK, but my world wasn't there.")
        self.assertIn("Connect 0.4.9", detail.meta.text())
        self.assertIn("Windows 11", detail.meta.text())
        self.assertIn(("status", "rep_000001", "seen"), client.calls, "opened: seen")
        self.assertTrue(detail.state_buttons["seen"].isChecked())
        self.assertEqual(len(detail.pictures), 1, "the picture came")
        self.assertTrue(detail.diagnostics.isHidden(), "diagnostics folded away")
        detail.diagnostics_button.click()
        self.assertFalse(detail.diagnostics.isHidden())

    def test_status_change_and_reply(self):
        view, client = self.view()
        view.rows_box.findChildren(admin_reports.ReportRow)[0].click()
        view.detail.state_buttons["fixed"].click()
        self.assertEqual(client.states["rep_000001"], "fixed")
        self.assertEqual(view.detail.pill.text.text(), "Fixed")
        self.assertFalse(view.detail.send.isEnabled())
        view.detail.reply.setPlainText("Fixed in the next build.")
        view.detail.send.click()
        self.assertEqual(client.replies["rep_000001"][0]["text"], "Fixed in the next build.")
        self.assertEqual(view.detail.note.text(), admin_reports.REPLIED)
        self.assertEqual(view.detail.reply.toPlainText(), "")
        client.conflict = True
        view.detail.reply.setPlainText("Another")
        view.detail.send.click()
        self.assertEqual(view.detail.note.text(), admin_reports.TOO_MANY)
        view.back_one()
        self.assertEqual(view.pages.currentIndex(), 0)


class AdminRowLayoutTests(unittest.TestCase):
    """build18: a row showed as an empty dark box (squeezed to 18 px). Shown for real, every part has room."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_row_is_tall_enough_and_its_words_show(self):
        from sharever_connect.components import apply_theme
        apply_theme(self.app)
        host = QWidget()
        host.resize(1200, 800)
        host.show()
        self.addCleanup(host.deleteLater)
        view = admin_reports.AdminReports(host, FakeAdmin(), None)
        self.addCleanup(view.deleteLater)
        view.show()
        for _ in range(20):
            self.app.processEvents()
        row = view.rows_box.findChildren(admin_reports.ReportRow)[0]
        self.assertGreaterEqual(row.height(), 56)
        for part in (row.title, row.line, row.pill):
            self.assertTrue(part.isVisible())
            self.assertGreaterEqual(part.height(), part.sizeHint().height(), f"{part} clipped")
            self.assertTrue(row.rect().contains(part.geometry()), f"{part} outside its row")
        self.assertEqual(row.title.shown_text(), "World vanished")
        self.assertEqual(row.pill.text.text(), "New")
        view.done(0)


class PlayerRepliesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_replies_show_under_my_report_with_a_dot_once(self):
        from sharever_connect.components import Dot
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = reports.ReportStore(Path(folder.name) / "r.json")
        store.add(reports.Entry("rep_000001", 1.0, "World vanished", "sent"))

        class Client:
            def mine(self):
                return [report_client.entry(summary(replies=[{"at": "2026-12-21T15:00:00Z", "text": "On it."}]))]

            def role(self):
                return "player"

        model = reports.Reports(store, Client(), names=set())
        first = reports_view.ReportsList(model)
        self.addCleanup(first.deleteLater)
        texts = [w.text() for w in first.findChildren(reports_view.QLabel)]
        self.assertIn("András: On it.", texts)
        self.assertEqual(len([d for d in first.findChildren(Dot) if d.toolTip() == "New reply"]), 1, "a new reply wears a dot")
        self.assertEqual(store.seen_replies(), {"rep_000001": 1})
        again = reports_view.ReportsList(model)
        self.addCleanup(again.deleteLater)
        self.assertEqual(len([d for d in again.findChildren(Dot) if d.toolTip() == "New reply"]), 0, "seen once: no dot")
        self.assertEqual(json.loads((Path(folder.name) / "r.json").read_text("utf-8"))["seen"], {"rep_000001": 1})


if __name__ == "__main__":
    unittest.main()
