"""build13 plan, step 6: in-app reports behind a hidden switch. Every word that leaves the PC is redacted:
passwords, keys, emails, IP addresses and Steam IDs never go. Sending talks only to a fake server here."""

import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from sharever_connect import reports
from sharever_connect.report_client import ReportsUnavailable
from sharever_connect.views import reports_view

SECRETS = {
    "password": "ServerAdminPassword=Hunter2Secret",
    "rcon": "rcon_password: 'tr0ub4dor'",
    "key": "sb_secret_ABCDEFGHijklmnop1234",
    "token": "Authorization: Bearer shv_abcdefghijklmnopqrstuvwx",
    "email": "someone.person@example.com",
    "ip4": "joined from 203.0.113.77:7777",
    "ip6": "via 2001:db8:85a3:0:0:8a2e:370:7334",
    "steam": "player 76561198000000042 left",
    "path": r"C:\Users\Somebody\AppData\Local\Sharever",
}
LEAKS = ("Hunter2Secret", "tr0ub4dor", "sb_secret_ABCDEFGH", "shv_abcdefghijkl", "someone.person@example.com",
         "203.0.113.77", "2001:db8:85a3", "76561198000000042", "Somebody", "MYPCNAME")


def png(width=8, height=8):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(0xFF2040)
    return reports_view.png_bytes(image)


class FakeServer:
    """A stand-in for sharever.app's reports: nothing real is ever called."""

    def __init__(self, role="player"):
        self.sent = []
        self.role_ = role

    def send(self, body):
        self.sent.append(body)
        return f"rep_{len(self.sent):06d}"

    def mine(self):
        return [{"report_id": "rep_000001", "created": 1.0, "title": "From the server", "status": "seen",
                 "pictures": 0, "diagnostics": False}] if self.sent else []

    def role(self):
        return self.role_

    def everyone(self):
        return [{"report_id": "rep_999999", "created": 2.0, "title": "Someone else's", "status": "sent",
                 "pictures": 1, "diagnostics": True}]


class RedactionTests(unittest.TestCase):
    def test_nothing_private_survives_redact(self):
        text = "\n".join(SECRETS.values()) + "\non MYPCNAME"
        clean = reports.redact(text, names={"MYPCNAME"})
        for leak in LEAKS:
            self.assertNotIn(leak, clean, leak)
        for mark in ("[steam id]", "[email]"):
            self.assertIn(mark, clean)

    def test_the_payload_redacts_every_field(self):
        draft = reports.Draft(text="It broke: " + " ".join(SECRETS.values()),
                              expected="My mail is someone.person@example.com",
                              diagnostics="\n".join(SECRETS.values()) + " MYPCNAME")
        body = reports.payload(draft, "0.4.9", names={"MYPCNAME"})
        whole = repr(body)
        for leak in LEAKS:
            self.assertNotIn(leak, whole, leak)
        self.assertEqual(body["appVersion"], "0.4.9")

    def test_without_attach_no_diagnostics_go(self):
        body = reports.payload(reports.Draft(text="x", diagnostics=None))
        self.assertNotIn("diagnostics", body)


class DraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_five_pictures_at_most_png_or_jpeg(self):
        draft = reports.Draft(text="x")
        for _ in range(5):
            self.assertTrue(draft.add_image(png()))
        self.assertFalse(draft.add_image(png()), "a sixth is refused")
        self.assertFalse(reports.Draft().add_image(b"GIF89a....."))
        self.assertFalse(reports.Draft().add_image(b"\x89PNG\r\n\x1a\n" + b"0" * reports.MAX_IMAGE_BYTES))
        body = reports.payload(draft)
        self.assertEqual(len(body["images"]), 5)
        self.assertTrue(base64.b64decode(body["images"][0]).startswith(reports.PNG))

    def test_text_is_needed_and_bounded(self):
        self.assertIsNotNone(reports.Draft().problem())
        self.assertIsNotNone(reports.Draft(text="x" * (reports.MAX_TEXT + 1)).problem())
        self.assertIsNone(reports.Draft(text="It broke").problem())

    def test_the_switch_is_hidden_and_off(self):
        self.assertFalse(reports.enabled({}))
        self.assertFalse(reports.enabled({"SHAREVER_REPORTS": "0"}))
        self.assertTrue(reports.enabled({"SHAREVER_REPORTS": "1"}))


class SendTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = reports.ReportStore(Path(folder.name) / "reports.json")

    def test_without_a_server_it_stays_on_this_pc(self):
        model = reports.Reports(self.store, None, names=set())
        entry, error = model.send(reports.Draft(text="Join didn't work for 203.0.113.77"))
        self.assertIsNone(error)
        self.assertEqual(entry.status, "saved")
        self.assertNotIn("203.0.113.77", entry.title)
        self.assertEqual([e.report_id for e in model.mine()], [entry.report_id])
        self.assertFalse(model.is_admin())
        self.assertEqual(model.everyone(), [])

    def test_a_full_disk_is_said_in_the_dialog_and_leaves_the_list_whole(self):
        from unittest import mock
        model = reports.Reports(self.store, None, names=set())
        first, _ = model.send(reports.Draft(text="First report"))
        with mock.patch.object(Path, "write_text", side_effect=OSError(28, "No space left on device")):
            entry, error = model.send(reports.Draft(text="Second report"))
        self.assertIsNone(entry, "the dialog stays open with the words")
        self.assertEqual(error, reports.NOT_KEPT)
        self.assertEqual([e.report_id for e in model.mine()], [first.report_id], "the old list is whole")
        self.assertFalse(self.store.path.with_suffix(".tmp").exists())
        sent = reports.Reports(self.store, FakeServer(), names=set())
        with mock.patch.object(Path, "write_text", side_effect=OSError(28, "No space left on device")):
            entry, error = sent.send(reports.Draft(text="Third report"))
        self.assertEqual(entry.status, "sent", "sent is sent, even when the list here can't grow")
        self.assertIn("disk may be full", error)

    def test_a_fake_server_gets_the_redacted_report_and_lists_mine(self):
        server = FakeServer()
        model = reports.Reports(self.store, server, "0.4.9", names=set())
        entry, error = model.send(reports.Draft(text="Broke " + SECRETS["password"]))
        self.assertIsNone(error)
        self.assertEqual(entry.status, "sent")
        self.assertNotIn("Hunter2Secret", repr(server.sent))
        self.assertEqual([e.status for e in model.mine()], ["seen"], "the server's word on status")
        self.assertEqual(model.everyone(), [], "a player never sees other players' reports")

    def test_only_an_admin_sees_everyone(self):
        model = reports.Reports(self.store, FakeServer(role="admin"), names=set())
        self.assertTrue(model.is_admin())
        self.assertEqual([e.title for e in model.everyone()], ["Someone else's"])

    def test_a_report_that_could_not_go_is_never_called_saved(self):
        """0.5.7 closed the form and said "It’s saved on this PC": only its first line was."""
        class Down(FakeServer):
            def send(self, body):
                raise ReportsUnavailable(self.why)
        server = Down()
        model = reports.Reports(self.store, server, names=set())
        for server.why, words in (("network", "internet connection"), ("unauthorized", "signed out"),
                                  ("rate_limited", "a lot of reports"), ("server_error", "in a minute")):
            entry, error = model.send(reports.Draft(text="x"))
            self.assertIsNone(entry, "the form stays open with everything in it")
            self.assertIn(words, error)
            self.assertNotIn("saved", error)
        self.assertEqual(self.store.load(), [])

    def test_a_damaged_list_reads_as_empty(self):
        self.store.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.store.load(), [])
        self.store.path.write_text('{"reports": [{"report_id": "x"}]}', encoding="utf-8")
        self.assertEqual(self.store.load(), [])


class ComposerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = FakeServer()
        self.model = reports.Reports(reports.ReportStore(Path(folder.name) / "r.json"), self.server, names=set())

    def composer(self):
        from PySide6.QtWidgets import QWidget
        host = QWidget()
        host.resize(400, 300)
        self.addCleanup(host.deleteLater)
        dialog = reports_view.ReportComposer(host, self.model, lambda: "check ok\n" + SECRETS["email"], host)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_diagnostics_are_on_and_the_preview_is_redacted(self):
        dialog = self.composer()
        self.assertTrue(dialog.attach.isChecked())
        dialog.toggle_preview()
        self.assertNotIn("someone.person@example.com", dialog.preview.toPlainText())
        self.assertIn("check ok", dialog.preview.toPlainText())

    def test_send_needs_words_and_sends_redacted(self):
        dialog = self.composer()
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.what.setPlainText("World vanished, " + SECRETS["steam"])
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.send()
        self.assertEqual(len(self.server.sent), 1)
        body = self.server.sent[0]
        self.assertNotIn("76561198000000042", repr(body))
        self.assertIn("diagnostics", body)
        self.assertEqual(dialog.result[0].status, "sent")

    def test_a_picture_of_connect_and_five_at_most(self):
        dialog = self.composer()
        for _ in range(5):
            dialog.grab_window()
        self.assertEqual(len(dialog.draft.images), 5)
        self.assertFalse(dialog.add_window.isEnabled())
        self.assertFalse(dialog.add_picture(png()))

    def test_each_picture_has_a_round_remove_on_its_corner(self):
        # 21 Dec, the owner: a picture could only be taken out from the preview.
        import time
        from PySide6.QtTest import QTest
        dialog = self.composer()
        dialog.parentWidget().show()
        dialog.show()
        for size in (8, 9, 10):
            dialog.add_picture(png(size, size))
        thumbs = [dialog.thumbs.itemAt(i).widget() for i in range(dialog.thumbs.count())
                  if isinstance(dialog.thumbs.itemAt(i).widget(), reports_view.Thumb)]
        self.assertEqual(len(thumbs), 3)
        for thumb in thumbs:
            self.assertTrue(thumb.remove.isVisibleTo(dialog), "always there, no hover needed")
            self.assertEqual(thumb.remove.toolTip(), "Remove")
            self.assertTrue(thumb.rect().contains(thumb.remove.geometry()), "on the picture's corner")
            self.assertGreater(thumb.remove.geometry().center().x(), thumb.width() / 2)
            self.assertLess(thumb.remove.geometry().center().y(), thumb.height() / 2)
        middle, last = thumbs[1], thumbs[2]
        start = last.x()
        QTest.mouseClick(middle.remove, __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.MouseButton.LeftButton)
        self.assertEqual(len(dialog.draft.images), 2, "out of the report at once")
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            self.app.processEvents()
        self.assertEqual(sum(isinstance(dialog.thumbs.itemAt(i).widget(), reports_view.Thumb)
                             for i in range(dialog.thumbs.count())), 2, "it is gone from the row")
        self.assertLess(last.x(), start, "the next picture slid into its place")
        self.assertTrue(dialog.add_window.isEnabled())

    def test_less_text_one_field_a_zone_and_discord_alone(self):
        # 21 Dec board: "What happened?", a dashed "Add pictures · up to 5", "+ N more" after pictures,
        # Discord left of Cancel and Send, Send dim until something is written.
        dialog = self.composer()
        dialog.parentWidget().show()
        dialog.show()
        self.assertEqual(dialog.what.placeholderText(), "What happened?")
        self.assertFalse(dialog.detail.isVisibleTo(dialog), "no intro line")
        self.assertTrue(dialog.zone.isVisibleTo(dialog))
        self.assertIn("Add pictures", dialog.zone.words.text())
        self.assertFalse(dialog.thumb_row.isVisibleTo(dialog))
        self.assertLess(dialog.discord.x(), dialog.cancel_button.x())
        self.assertLess(dialog.cancel_button.x(), dialog.confirm_button.x())
        self.assertEqual((dialog.discord.text(), dialog.cancel_button.text()), ("Discord", "Cancel"))
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.add_picture(png(8, 8))
        dialog.add_picture(png(9, 9))
        self.assertFalse(dialog.zone.isVisibleTo(dialog))
        self.assertTrue(dialog.more.isVisibleTo(dialog))
        self.assertEqual(dialog.more.words.text(), "+ 3 more")
        for size in (10, 11, 12):
            dialog.add_picture(png(size, size))
        self.assertFalse(dialog.more.isVisibleTo(dialog), "full: no more")
        dialog.what.setPlainText("Join broke")
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_close_or_esc_sends_nothing(self):
        dialog = self.composer()
        dialog.what.setPlainText("half written")
        dialog.reject()
        self.assertEqual(self.server.sent, [])

    def test_reports_list_shows_everyone_only_to_an_admin(self):
        self.model.send(reports.Draft(text="mine"))
        listing = reports_view.ReportsList(self.model)
        self.addCleanup(listing.deleteLater)
        self.assertFalse(listing.admin)
        self.model.client = FakeServer(role="admin")
        listing.refresh()
        self.assertTrue(listing.admin)
        self.assertEqual(len(listing.everyone), 1)


if __name__ == "__main__":
    unittest.main()


class WindowSwitchTests(unittest.TestCase):
    """The switch decides: off, Report a problem is the old copy-and-save dialog; on, the in-app report."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self, on):
        from tests.test_ui import IDLE, ScreenTests
        screens = ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        with patch.dict("os.environ", {reports.SWITCH: "1" if on else "0"}):
            return screens.make(IDLE)

    def menu_words(self, window):
        return [a.text() for a in window.more_menu.actions() if a.text() and a.isVisible()]   # what is offered

    def test_off_by_default(self):
        window = self.window(False)
        self.assertIsNone(window.ctx.reports)
        self.assertNotIn("My reports", self.menu_words(window))
        with patch("sharever_connect.views.welcome.ReportDialog.exec") as old, \
                patch("sharever_connect.views.reports_view.ReportComposer.exec") as new:
            window.report_problem()
        old.assert_called_once()
        new.assert_not_called()

    def test_on_it_opens_the_in_app_report(self):
        window = self.window(True)
        self.assertIsNotNone(window.ctx.reports)
        self.assertFalse(window.ctx.reports.can_send, "no reports server yet: kept on this PC")
        self.assertIn("My reports", self.menu_words(window))
        with patch("sharever_connect.views.reports_view.ReportComposer.exec") as new:
            window.report_problem()
        new.assert_called_once()


class CopyFallbackTests(unittest.TestCase):
    """Until sharever.app takes reports: Copy carries the Diagnostics checks too, redacted (20 Dec, the owner: every
    diagnostic a fix needs, at once)."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_copy_adds_a_redacted_diagnostics_summary(self):
        from PySide6.QtGui import QGuiApplication
        from sharever_connect.views.welcome import ReportDialog
        summary = "[ok] Sharever connection: Connected · player@example.com · C:\\Users\\Someone\\Saves · 203.0.113.9"
        dialog = ReportDialog(None, save_diagnostics=lambda: None, discord="", diagnostics_text=lambda: summary)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.attach.isChecked(), "on unless the player turns it off")
        dialog.note.setPlainText("Join didn't work")
        dialog.copy()
        copied = QGuiApplication.clipboard().text()
        self.assertIn("Diagnostics:", copied)
        self.assertIn("Sharever connection", copied)
        for private in ("player@example.com", "Someone", "203.0.113.9"):
            self.assertNotIn(private, copied)
        dialog.attach.setChecked(False)
        dialog.copy()
        self.assertNotIn("Diagnostics:", QGuiApplication.clipboard().text())
