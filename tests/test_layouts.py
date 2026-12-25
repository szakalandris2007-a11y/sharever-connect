"""Reading a layout never leaves Python an item Qt may delete (the crash of 23 Dec)."""
import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QSizePolicy, QSpacerItem, QVBoxLayout, QWidget

from sharever_connect import layouts

APP = QApplication.instance() or QApplication([])


class LayoutTests(unittest.TestCase):
    def test_widgets_inner_layouts_and_spacers_live_on(self):
        page, label, inner = QWidget(), QLabel("one"), QHBoxLayout()
        spacer = QSpacerItem(3, 5, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        box = QVBoxLayout(page)
        box.addWidget(label)
        box.addLayout(inner)
        box.addItem(spacer)
        for _ in range(3):
            self.assertIs(layouts.widget_at(box, 0), label)
            self.assertIs(layouts.layout_at(box, 1), inner)
            self.assertEqual((layouts.widget_at(box, 2), layouts.layout_at(box, 2)), (None, None))
            self.assertEqual((layouts.widget_at(box, 9), layouts.layout_at(box, 0)), (None, None))
        inner.addWidget(QLabel("two"))
        self.assertEqual((inner.count(), label.text(), spacer.sizeHint().height()), (1, "one", 5))
        box.removeWidget(label)
        self.assertEqual(box.count(), 2)

    def test_what_takes_room_and_what_is_a_space(self):
        page, label, hidden = QWidget(), QLabel("one"), QLabel("two")
        box = QVBoxLayout(page)
        box.addWidget(label)
        box.addWidget(hidden)
        box.addSpacing(4)
        box.addLayout(QHBoxLayout())
        hidden.hide()
        for _ in range(3):
            self.assertEqual([layouts.shows_at(box, i) for i in range(5)], [True, False, False, False, False])
            self.assertEqual([layouts.space_at(box, i) for i in range(5)], [False, False, True, False, False])

    def test_the_app_reads_layouts_only_this_way(self):
        for path in Path(layouts.__file__).parent.rglob("*.py"):
            if path.name != "layouts.py":
                self.assertNotIn(".itemAt(", path.read_text(encoding="utf-8"), path.name)
        self.assertTrue(re.search("invalidate", Path(layouts.__file__).read_text(encoding="utf-8")))

    def test_the_text_checkers_leave_no_item_behind(self):
        """They read every layout of a page. Their own reads left items behind, and the next number field made at
        such an address ended the process (25 Dec: 7 of 100 runs)."""
        import gc

        import shiboken6
        from PySide6.QtWidgets import QWidgetItem

        from tests.layout_fit import every_problem

        def held():
            gc.collect()
            return sum(1 for thing in gc.get_objects() if type(thing) is QWidgetItem and shiboken6.isValid(thing))

        page = QWidget()
        box, inner = QVBoxLayout(page), QHBoxLayout()
        box.addLayout(inner)
        for layout in (box, inner):
            for words in ("one", "two", "three"):
                layout.addWidget(QLabel(words))
        page.resize(300, 200)
        page.show()
        APP.processEvents()
        before = held()
        every_problem(page)
        self.assertEqual(held(), before)
        for name in ("layout_fit.py", "test_no_clipping.py"):
            self.assertNotIn(".itemAt(", (Path(__file__).parent / name).read_text(encoding="utf-8"), name)
        page.deleteLater()


if __name__ == "__main__":
    unittest.main()
