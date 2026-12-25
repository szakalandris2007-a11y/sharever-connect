"""What only looking at the screens found (24 Dec): no text was cut, and it still looked wrong."""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QLabel

from sharever_connect import mods_ai, mods_api
from sharever_connect.components import Dialog, apply_theme
from sharever_connect.mods_api import ModEntry
from sharever_connect.views import mods_doctor
from sharever_connect.views.mods_host import ModUpdatesCard

APP = QApplication.instance() or QApplication([])
MODS = tuple(ModEntry(str(1000 + n), f"Mod number {n}") for n in range(1, 22))


class SeenByEye(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        apply_theme(APP)

    def shown(self, widget, width, height):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.hide)
        widget.resize(width, height)
        widget.show()
        for _ in range(4):
            APP.processEvents()
        return widget

    def test_update_between_sessions_is_one_line_beside_its_tag(self):
        for width in (560, 975):
            card = self.shown(ModUpdatesCard(lambda mode: None), width, 400)
            title = card.auto.title
            line = title.fontMetrics().lineSpacing()
            self.assertLess(title.height(), 2 * line, width)
            self.assertGreaterEqual(title.width(), title.fontMetrics().horizontalAdvance(title.text()), width)
            tag, = [part for part in card.auto.findChildren(QLabel) if part.text() == "Default"]
            self.assertLess(tag.height(), 2 * line, "the tag is a small chip, not as tall as the row")

    def test_mod_doctor_has_one_scroll_bar_on_a_small_screen(self):
        subject = SimpleNamespace(name="Ragnarok", mods=MODS, map_id=None, where="world", can_edit=True, blocked="")
        api = mods_api.ModsApi(lambda path, body: {})
        for size in ((1920, 1032), (1536, 826), (1280, 688), (1092, 566), (960, 516)):
            place = SimpleNamespace(availableGeometry=lambda size=size: QRect(0, 0, *size), devicePixelRatio=lambda: 1.0)
            with mock.patch.object(Dialog, "screen", lambda dialog, place=place: place, create=True), \
                    mock.patch.object(mods_doctor.DoctorPanel, "check_rules", lambda panel: None):
                dialog = mods_doctor.DoctorDialog(None, subject, api)
                self.addCleanup(dialog.deleteLater)
                dialog.fit()
            self.assertIsNone(dialog.scroller, f"{size}: the dialog scrolls and the panel in it too")
            self.assertLessEqual(dialog.height(), size[1])

    def test_the_lines_of_both_order_boxes_stay_together(self):
        plan = mods_ai.plan(mods_api.Fix("reorder", (), (), tuple(m.id for m in (MODS[9], *MODS[:9], *MODS[10:]))), MODS)
        long = {**mods_ai.names(MODS), MODS[8].id: "A mod with a name that needs two or three lines in its box " * 2}
        dialog = self.shown(mods_doctor.FixDialog(None, plan, long), 600, 500)
        for box in {part.parentWidget() for part in dialog.findChildren(QLabel) if part.text() in ("Now", "After")}:
            lines = sorted(box.findChildren(QLabel), key=lambda part: part.y())
            for part in lines:   # stretched to fill the box, a line's words stood in the middle of an empty band
                wanted = part.heightForWidth(part.width()) if part.wordWrap() else part.sizeHint().height()
                self.assertLessEqual(part.height(), wanted + 2, part.text())


if __name__ == "__main__":
    unittest.main()
