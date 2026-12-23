"""Choosing a list in a dialog (Add to which list?, Publish to Community) with many lists and long names: every
list stays reachable in a scroll area and a long name ends in "…" instead of widening the dialog. Local only."""

import unittest
from types import SimpleNamespace

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect.components import apply_theme
from sharever_connect.views import mods_community, mods_dialogs

APP = QApplication.instance() or QApplication([])
MOST_WIDTH = 560


def many_lists(count=15, length=80):
    return [SimpleNamespace(id=f"list-{n}", name=(f"List {n:02d} " + "W" * length)[:length], mod_count=n + 1,
                            kind="mods", mine=True) for n in range(count)]


class ListChoices(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)
        self.parent = QWidget()
        self.parent.resize(1180, 820)
        self.addCleanup(self.parent.deleteLater)

    def tearDown(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def check(self, dialog, controls, lists, rows):
        self.assertEqual(len(controls), len(lists), "every list is offered, not only the first 12")
        holder = rows.widget()
        for control, item in zip(controls, lists):
            self.assertTrue(holder.isAncestorOf(control), "every row is inside the scroll area")
            self.assertIn(item.name, control.accessibleName(), "the whole name stays the accessible name")
            self.assertIn("…", control.text(), "a long name ends in …")
            self.assertLessEqual(control.sizeHint().width(), MOST_WIDTH)
        self.assertLessEqual(rows.height(), mods_dialogs.ROWS_HEIGHT)
        dialog.adjustSize()
        self.assertLessEqual(dialog.width(), MOST_WIDTH)
        self.assertLessEqual(dialog.sizeHint().width(), MOST_WIDTH)
        dialog.show()
        self.addCleanup(dialog.close)
        APP.processEvents()
        self.assertLessEqual(dialog.width(), MOST_WIDTH)
        self.assertGreater(holder.height(), rows.viewport().height(), "more lists than fit: they scroll")
        rows.verticalScrollBar().setValue(rows.verticalScrollBar().maximum())   # the last list can be reached
        last = controls[-1]
        bottom = last.mapTo(holder, last.rect().bottomLeft()).y() - rows.verticalScrollBar().value()
        self.assertLessEqual(bottom, rows.viewport().height() + 1)

    def test_add_to_list_offers_every_list_and_elides_long_names(self):
        lists = many_lists()
        dialog = mods_dialogs.AddToList(self.parent, lists)
        controls = [dialog.choices[item.id] for item in lists]
        self.check(dialog, controls, lists, dialog.rows)
        controls[14].click()
        self.assertIs(dialog.chosen, lists[14])

    def test_publish_offers_every_list_and_elides_long_names(self):
        lists = many_lists()
        model = SimpleNamespace(publishable=lambda: tuple(lists))
        dialog = mods_community.PublishDialog(self.parent, model, lambda *a: None)
        controls = dialog.choices.buttons()
        self.check(dialog, controls, lists, dialog.rows)
        self.assertEqual([c.property("listId") for c in controls], [item.id for item in lists])
        controls[14].setChecked(True)
        self.assertIs(dialog.chosen(), lists[14])
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_a_short_name_is_shown_whole(self):
        lists = [SimpleNamespace(id="a", name="Weekend", mod_count=2, kind="mods", mine=True)]
        dialog = mods_dialogs.AddToList(self.parent, lists)
        self.assertEqual(dialog.choices["a"].text(), "Weekend · 2 mods")


if __name__ == "__main__":
    unittest.main()
