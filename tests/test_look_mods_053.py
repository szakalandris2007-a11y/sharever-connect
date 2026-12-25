"""Look faults in Mods, Mod Doctor and the dialogs that only the pictures showed (0.5.3)."""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QScrollArea, QWidget

from sharever_connect.components import Dialog, apply_theme

APP = QApplication.instance() or QApplication([])


def settle():
    for _ in range(4):
        APP.processEvents()


class Look(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        apply_theme(APP)

    def setUp(self):
        APP.setProperty("reduceMotion", True)
        self.addCleanup(APP.setProperty, "reduceMotion", False)

    def shown(self, widget):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.hide)
        widget.show()
        settle()
        return widget

    def on_screen(self, width, height):
        place = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, width, height), devicePixelRatio=lambda: 1.0)
        patch = mock.patch.object(Dialog, "screen", lambda dialog: place, create=True)
        patch.start()
        self.addCleanup(patch.stop)


class ScrollingDialog(Look):
    def dialog(self, tall):
        dialog = Dialog(None, "A title", "A line of words.", confirm="Save")
        self.block = QWidget()
        self.block.setFixedHeight(tall)
        dialog.body.addWidget(self.block)
        self.shown(dialog)
        dialog.arrival.finish()
        settle()
        return dialog

    def test_the_content_keeps_clear_of_the_scroll_bar(self):
        self.on_screen(1000, 500)
        dialog = self.dialog(900)
        bar = dialog.scroller.verticalScrollBar()
        self.assertTrue(bar.isVisible())
        end = self.block.mapTo(dialog, QPoint(self.block.width(), 0)).x()
        self.assertGreaterEqual(bar.mapTo(dialog, QPoint(0, 0)).x() - end, 12)

    def test_no_room_is_kept_when_nothing_scrolls(self):
        self.on_screen(1000, 500)
        dialog = self.dialog(900)
        self.block.setFixedHeight(60)
        dialog.fit()
        settle()
        self.assertFalse(dialog.scroller.verticalScrollBar().isVisible())
        self.assertEqual(self.block.width(), dialog.width() - 44)

    def test_a_bar_goes_when_the_words_fit_without_it(self):
        class Words(QWidget):
            """One line taller in the width a scroll bar leaves (396 px is the whole width)."""

            def __init__(self):
                super().__init__()
                policy = self.sizePolicy()
                policy.setHeightForWidth(True)
                self.setSizePolicy(policy)

            def hasHeightForWidth(self):   # noqa: N802
                return True

            def heightForWidth(self, width):   # noqa: N802
                return 300 if width >= 396 else 320

        self.on_screen(1000, 300)
        dialog = Dialog(None, "A title")
        dialog.body.addWidget(Words())
        self.shown(dialog)
        bar = dialog.scroller.verticalScrollBar()
        self.assertTrue(bar.isVisible())
        content = dialog.scroller.widget().height()
        self.on_screen(1000, 1 + int((content - 20 + dialog.height() - dialog.scroller.height()) / 0.9))
        dialog.fit()
        settle()
        self.assertFalse(bar.isVisible(), "300 px of words fit: the bar only made them 320")

    def test_a_fine_line_shows_that_there_is_more(self):
        self.on_screen(1000, 500)
        dialog = self.dialog(900)
        line = dialog.scroller.geometry().bottom() + 1

        def drawn():
            picture = dialog.grab().toImage()
            return picture.pixelColor(100, line) != picture.pixelColor(100, line + 2)
        self.assertTrue(drawn())
        bar = dialog.scroller.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.assertFalse(drawn(), "at the end nothing is cut")


class CollectionNames(Look):
    def test_the_names_stand_on_the_dialogs_own_colour(self):
        from sharever_connect.views.mods_browse import ImportCollection
        dialog = self.shown(ImportCollection(None, None, lambda mods: None))
        dialog.found = [SimpleNamespace(title="Structures Plus (S+)"), SimpleNamespace(title="Awesome Spyglass!")]
        dialog.show_found()
        dialog.arrival.finish()
        settle()
        picture = dialog.grab().toImage()
        names = dialog.scroll.geometry()
        self.assertEqual(picture.pixelColor(names.right() - 2, names.top() + 2), picture.pixelColor(names.right() - 2,
                                                                                                    names.top() - 4))
        self.assertLess(names.height(), 60, "two names take two lines, not a box")
        self.assertEqual(dialog.scroll.verticalScrollBar().maximum(), 0)


class SheetOverThePage(Look):
    def sheet(self):
        from sharever_connect.views import mod_sheet
        from sharever_connect.workshop_search import WorkshopItem
        area = QScrollArea()
        area.setWidgetResizable(True)
        page = QWidget()
        page.setMinimumHeight(3000)
        area.setWidget(page)
        area.resize(1000, 700)
        self.shown(area)
        with mock.patch.object(mod_sheet.ModSheet, "load", lambda sheet: None):
            sheet = mod_sheet.ModSheet(area, WorkshopItem("731604991", "Structures Plus"))
        sheet.open()
        settle()
        return area, sheet

    def test_the_pages_scroll_bar_stays_under_the_sheet(self):
        area, sheet = self.sheet()
        area.resize(1010, 640)   # laid out again: Qt puts its scroll bar on top
        settle()
        middle = area.verticalScrollBar().mapTo(area, area.verticalScrollBar().rect().center())
        found = area.childAt(middle)
        self.assertTrue(found is sheet or sheet.isAncestorOf(found), found)

    def test_a_mod_without_a_picture_has_a_square_not_a_floating_icon(self):
        area, sheet = self.sheet()
        square = sheet.picture
        picture = area.grab().toImage()
        spot = square.mapTo(area, QPoint(square.width() // 2, 12))
        beside = square.mapTo(area, QPoint(square.width() // 2, -6))
        self.assertNotEqual(picture.pixelColor(spot), picture.pixelColor(beside))


class SaidOnce(Look):
    def test_a_world_without_mods_says_each_thing_once(self):
        from sharever_connect.views.mod_picker import ModPicker
        for headed in (True, False):   # under a heading that says "No mods", and on its own (New world)
            picker = self.shown(ModPicker(lookup=lambda ids: {}, workshop=False, headed=headed))
            picker.set_mods(())
            said = [part.text() for part in picker.findChildren(QLabel) if part.isVisible() and part.text()]
            said += [part.placeholderText() for part in picker.findChildren(QLineEdit) if part.isVisible()]
            for words, times in (("No mods", 0 if headed else 1), ("top to bottom", 0),
                                 ("Steam link or ID", 1)):
                self.assertEqual(sum(words in line for line in said), times, (headed, words, said))


class ModDoctorWords(Look):
    def test_the_line_of_todays_checks_names_deep_checks_once(self):
        from sharever_connect import mods_ai, mods_api
        from sharever_connect.views import mods_doctor
        allowance = mods_ai.Allowance()
        allowance.note("ai", 20)
        allowance.note("deep", 3)
        subject = SimpleNamespace(name="L", mods=(mods_api.ModEntry("731604991", "S+"),), map_id=None, where="list",
                                  can_edit=True, blocked="")
        with mock.patch.object(mods_doctor.DoctorPanel, "check_rules", lambda panel: None):
            panel = mods_doctor.DoctorPanel(subject, mods_api.ModsApi(lambda path, body: {}), allowance=allowance)
        self.addCleanup(panel.deleteLater)
        panel.redraw()
        self.assertEqual(panel.cost.text().casefold().count("deep check"), 1, panel.cost.text())


class GuideRail(Look):
    def test_the_steps_stand_in_the_middle_with_and_without_back(self):
        from sharever_connect.views import guide
        ctx = SimpleNamespace(hosting=None, preparation=None, device=None, view=None)
        window = QWidget()
        window.resize(900, 700)
        self.shown(window)
        shown = guide.SetupGuide(ctx, SimpleNamespace(welcomed=False, invited=False, hosted=False), window)
        shown.setGeometry(window.rect())
        shown.show()
        for back in (False, True):
            shown.back.setVisible(back)
            settle()
            middle = shown.rail.mapTo(shown.panel, QPoint(0, 0)).x() + shown.rail.width() / 2
            self.assertAlmostEqual(middle, shown.panel.width() / 2, delta=1, msg=f"Back: {back}")
            first, last = shown.rail.centre(0).x(), shown.rail.centre(len(guide.STEPS) - 1).x()
            self.assertAlmostEqual(first + last, shown.rail.width(), delta=1, msg="drawn in its own middle")


if __name__ == "__main__":
    unittest.main()
