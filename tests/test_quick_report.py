"""F8 (0.5.6): Report a problem from anywhere, with a picture of Connect that the player sees before it is sent."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QLineEdit, QPlainTextEdit

from sharever_connect import quick_report, reports
from sharever_connect.components import Dialog
from sharever_connect.views import reports_view
from sharever_connect.views.common import SETTINGS, WORLDS
from tests.test_report_pictures import noisy
from tests.test_reports import ComposerTests, png
from tests.test_shortcuts import Keys

F8 = Qt.Key.Key_F8


class QuickReportTests(Keys):
    def taken(self, window):
        """What F8 hands to the report: patched so that no dialog waits."""
        found = []

        def report():
            found.append(window.keys.quick_report.picture)
        return found, patch.object(type(window), "report_problem", lambda _self: report())

    def test_f8_opens_the_report_with_a_picture_from_every_page(self):
        window = self.app_window()
        for page in (WORLDS, SETTINGS):
            self.go(window, page)
            found, patched = self.taken(window)
            with patched:
                self.press(window, F8)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].deviceIndependentSize().toSize(), window.size())
        self.assertIsNone(window.keys.quick_report.picture, "kept for that one report only")

    def test_f8_works_from_a_dialog_and_the_dialog_is_in_the_picture(self):
        window = self.app_window()
        dialog = Dialog(window, "Delete Island Crew?", "It can't be undone.", confirm="Delete world")
        self.addCleanup(dialog.deleteLater)
        dialog.open()
        dialog.activateWindow()
        self.pump(6)
        window.keys.quick_report.front_changed()   # offscreen Qt doesn't always say that the front window changed
        found, patched = self.taken(window)
        with patched:
            QTest.keyClick(dialog, F8)
            self.pump(2)
        self.assertEqual(len(found), 1)
        ratio = found[0].devicePixelRatio()
        middle = dialog.mapToGlobal(dialog.rect().center()) - window.mapToGlobal(QPoint(0, 0))
        spot = QRect(int((middle.x() - 40) * ratio), int((middle.y() - 20) * ratio), int(80 * ratio), int(40 * ratio))
        with_dialog = found[0].copy(spot).toImage()
        without = quick_report.picture_of(window, dialogs=False).copy(spot).toImage()
        self.assertNotEqual(with_dialog, without)
        dialog.reject()

    def test_a_second_f8_does_nothing_while_the_report_is_open(self):
        window = self.app_window()
        opened = []

        def report(_self):
            opened.append(1)
            window.keys.quick_report.run()
        with patch.object(type(window), "report_problem", report):
            self.press(window, F8)
        self.assertEqual(opened, [1])

    def test_secrets_are_covered(self):
        window = self.app_window()
        self.go(window, WORLDS)
        host = window.stack.currentWidget()
        made = []
        for index, (widget, words, name, secret) in enumerate((
                (QLineEdit, "hunter22", "World password", True), (QLineEdit, "island", "Search worlds", False),
                (QLabel, "Signed in as someone.person@example.com", "", True), (QLabel, "Island Crew", "", False),
                (QPlainTextEdit, "ServerPassword=hunter22", "Lines", True))):
            part = widget(host)
            part.setPlainText(words) if widget is QPlainTextEdit else part.setText(words)
            part.setAccessibleName(name)
            part.setGeometry(20, 20 + index * 60, 320, 40)
            part.show()
            part.raise_()
            made.append((part, secret, words))
        self.pump(3)
        picture = quick_report.picture_of(window).toImage()
        ratio = picture.devicePixelRatio()
        for part, secret, words in made:
            at = part.mapTo(window, QPoint(0, 0))
            colours = {picture.pixel(int((at.x() + x) * ratio), int((at.y() + 20) * ratio)) for x in range(8, 300, 2)}
            covered = colours == {QColor(quick_report.COVER).rgb()}
            self.assertEqual(covered, secret, words)

    def test_the_composer_shows_f8s_picture(self):
        window = self.app_window()
        model = reports.Reports(reports.ReportStore(self.paths_file()), None, names=set())
        quick = window.keys.quick_report
        quick.picture = quick_report.picture_of(window)
        with_picture = reports_view.ReportComposer(window, model, None, window)
        quick.picture = None
        without = reports_view.ReportComposer(window, model, None, window)
        self.addCleanup(with_picture.deleteLater)
        self.addCleanup(without.deleteLater)
        self.assertEqual((len(with_picture.draft.images), len(without.draft.images)), (1, 0),
                         "the menu's Report a problem adds no picture by itself")

    def paths_file(self):
        import tempfile
        from pathlib import Path
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name) / "r.json"


class PictureTests(ComposerTests):
    locals().update({n: None for n in dir(ComposerTests) if n.startswith("test_")})

    def test_a_picture_alone_is_big_and_more_are_small(self):
        dialog = self.composer()
        dialog.add_picture(reports_view.png_bytes(noisy(320, 200)))
        thumb = dialog.thumb_row.findChildren(reports_view.Thumb)[0]
        self.assertGreater(thumb.width(), 200)
        self.assertTrue(thumb.rect().contains(thumb.remove.geometry()))
        dialog.add_picture(png(9, 9))
        self.assertEqual({t.size().toTuple() for t in dialog.thumb_row.findChildren(reports_view.Thumb)},
                         {(reports_view.THUMB, reports_view.THUMB)})

    def test_a_click_shows_it_larger(self):
        dialog = self.composer()
        dialog.add_picture(png(40, 30))
        thumb = dialog.thumb_row.findChildren(reports_view.Thumb)[0]
        with patch("sharever_connect.views.admin_reports.PictureView.exec") as shown:
            QTest.mouseClick(thumb, Qt.MouseButton.LeftButton, pos=QPoint(10, thumb.height() - 10))
        shown.assert_called_once()

    def test_it_can_be_taken_off_before_sending(self):
        dialog = self.composer()
        dialog.add_picture(png(40, 30))
        dialog.thumb_row.findChildren(reports_view.Thumb)[0].remove.click()
        dialog.what.setPlainText("Join does nothing")
        dialog.send()
        self.assertEqual(self.server.sent[0]["images"], [])


if __name__ == "__main__":
    unittest.main()
