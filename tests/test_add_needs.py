"""0.5.0 security: Add to world shows every mod the server says it needs, by name, each with its own "Add with
it", and adds only the ones left on. Local fakes only."""

import unittest
from types import SimpleNamespace

from sharever_connect.views import mods_browse
from sharever_connect.workshop_search import WorkshopItem
from tests.test_mod_sheet import ETERNAL, PRIMAL, ModsPageBase

STRANGER = "1999447172"


class NeedsByName(ModsPageBase):
    def test_each_needed_mod_is_named_and_can_be_left_out(self):
        self.view.model.ctx.client_mods = SimpleNamespace(details={ETERNAL: SimpleNamespace(title="ARK Eternal")})
        item = WorkshopItem(PRIMAL, "Primal Fear", requires=(ETERNAL, STRANGER))
        dialog = mods_browse.AddToWorld(None, self.view.model, item, self.view.toast)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(list(dialog.keep), [ETERNAL, STRANGER])
        names = [switch.accessibleName() for switch in dialog.keep.values()]
        self.assertEqual(names, ["Add ARK Eternal with this mod", f"Add Mod {STRANGER} with this mod"])
        self.assertIn("with 2 mods it needs", dialog.what.text.text())
        dialog.keep[STRANGER].setChecked(False)
        self.assertIn("with 1 mod it needs", dialog.what.text.text())
        dialog.accept()
        self.assertEqual([mod["id"] for mod in self.site.mods], [ETERNAL, PRIMAL], "the one left off never goes in")

    def test_all_left_off_adds_only_the_mod(self):
        item = WorkshopItem(PRIMAL, "Primal Fear", requires=(ETERNAL,))
        dialog = mods_browse.AddToWorld(None, self.view.model, item, self.view.toast)
        self.addCleanup(dialog.deleteLater)
        dialog.keep[ETERNAL].setChecked(False)
        self.assertNotIn("it needs", dialog.what.text.text())
        dialog.accept()
        self.assertEqual([mod["id"] for mod in self.site.mods], [PRIMAL])

    def test_at_most_fifty_come_along(self):
        many = tuple(str(1_000_000 + n) for n in range(80))
        dialog = mods_browse.AddToWorld(None, self.view.model, WorkshopItem(PRIMAL, "Primal Fear", requires=many),
                                        self.view.toast)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(len(dialog.keep), mods_browse.NEEDS_SHOWN)
        self.assertEqual(len(dialog.chosen_needs()), mods_browse.NEEDS_SHOWN)


class WorldRowsKeepTheirHeight(ModsPageBase):
    """22 Dec (shot 20): picking a world made the line under the needs wrap to two lines, but the dialog kept its
    old height, so its rows were squeezed: the world rows at 34 px, "Ragnarok Trio" cut at the bottom."""

    def test_picking_a_world_grows_the_dialog_not_squeezes_its_rows(self):
        from PySide6.QtWidgets import QApplication, QWidget
        self.view.model._worlds = lambda: [("w1", "Island Crew"), ("w2", "Ragnarok Trio")]
        self.view.model.ctx.client_mods = SimpleNamespace(details={ETERNAL: SimpleNamespace(title="Feral Tiers")})
        item = WorkshopItem(PRIMAL, "Feral Tiers: Extinction Pack", requires=(ETERNAL, "1234567", STRANGER))
        dialog = mods_browse.AddToWorld(None, self.view.model, item, self.view.toast)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)
        QWidget.show(dialog)
        for _ in range(3):
            QApplication.processEvents()
        dialog.rows["w1"].click()
        for _ in range(3):
            QApplication.processEvents()
        for row in dialog.rows.values():
            self.assertGreaterEqual(row.height(), row.minimumSizeHint().height(), row.title.text())
            wanted = row.title.heightForWidth(row.title.width())   # its words at this width, as sizeHint() may not be
            self.assertGreaterEqual(row.title.height(), wanted if wanted > 0 else row.title.sizeHint().height())
        layout = dialog.layout()
        self.assertGreaterEqual(dialog.height(), layout.totalHeightForWidth(dialog.width()), "as tall as it needs")


    def test_a_fit_lays_out_only_the_dialog_itself(self):
        """build23 review: each fit flushed the whole app's posted layout requests (pages behind the dialog too),
        once per keystroke in some dialogs. Only the dialog's own widgets are laid out now."""
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
        from sharever_connect.components import Dialog

        class Count(QObject):
            def __init__(self):
                super().__init__()
                self.seen = 0

            def eventFilter(self, watched, event):
                if event.type() == QEvent.Type.LayoutRequest:
                    self.seen += 1
                return False

        behind = QWidget()
        QVBoxLayout(behind)
        self.addCleanup(behind.deleteLater)
        outside, inside = Count(), Count()
        behind.installEventFilter(outside)
        dialog = Dialog(None, "Rename", "A dialog's words.", confirm="Rename", cancel="Cancel")
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)
        QWidget.show(dialog)
        for _ in range(3):
            QApplication.processEvents()
        dialog.installEventFilter(inside)
        outside.seen = 0   # its own first layout ran above
        QApplication.postEvent(behind, QEvent(QEvent.Type.LayoutRequest))
        QApplication.postEvent(dialog, QEvent(QEvent.Type.LayoutRequest))
        dialog.fit()
        self.assertEqual(inside.seen, 1, "the dialog's own request ran in the fit")
        self.assertEqual(outside.seen, 0, "a widget outside the dialog waited for the event loop")
        QApplication.processEvents()
        self.assertEqual(outside.seen, 1)

if __name__ == "__main__":
    unittest.main()
