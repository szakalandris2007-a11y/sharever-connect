"""The component playground (redesign phase 1) builds offscreen, shows every section and fits 1280×820."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel

from sharever_connect.components import apply_theme
from sharever_connect.playground import BUTTON_KINDS, LABEL_ROLES, Playground


class PlaygroundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_every_section_builds_and_nothing_is_wider_than_the_page(self):
        page = Playground()
        self.addCleanup(page.deleteLater)
        page.resize(1280, 820)
        page.show()
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(list(page.sections), ["Colours", "Type", "Buttons", "Status", "Progress", "Steps",
                                               "Controls", "Text links", "Notices", "Motion", "Games", "Map picker"])
        roles = {item.property("role") for item in page.findChildren(QLabel)}
        self.assertTrue(set(LABEL_ROLES) <= roles, set(LABEL_ROLES) - roles)
        kinds = {item.property("kind") for item in page.findChildren(QAbstractButton)}
        self.assertTrue(set(BUTTON_KINDS) <= kinds, set(BUTTON_KINDS) - kinds)
        scroll = page.findChild(type(page.layout().itemAt(0).widget()))
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        self.assertFalse(page.grab().isNull())


if __name__ == "__main__":
    unittest.main()
