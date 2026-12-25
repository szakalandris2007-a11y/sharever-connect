"""An "&" in a button's, a box's or a menu's words shows as written and is never a shortcut (24 Dec: Mods, Browse said
"Looks _sound"). layout_fit.every_problem looks for the same on every page and dialog it walks."""

import ast
import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import plain_buttons
from sharever_connect.components import Collapsible, SettingRow, Toggle, button
from sharever_connect.popover import PopMenu
from tests.layout_fit import shortcut_marks

APP = Path(plain_buttons.__file__).parent
TOM = "Tom & Jerry"
KINDS = ("QPushButton", "QToolButton", "QRadioButton", "QCheckBox")


class PlainButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def kept(self, widget):
        self.addCleanup(widget.deleteLater)
        return widget

    def test_words_go_in_and_come_back_as_written_without_a_shortcut(self):
        for kind in KINDS:
            made = getattr(plain_buttons, kind)
            for words in (TOM, "Looks & sound", "&", "&&", "A && B &", "S&P", "plain", ""):
                control = self.kept(made() if kind == "QToolButton" else made(words))
                control.setText(words)
                with self.subTest(kind=kind, words=words):
                    self.assertEqual(control.text(), words)
                    self.assertTrue(control.shortcut().isEmpty())
                    self.assertEqual(QtWidgets.QAbstractButton.text(control), words.replace("&", "&&"))
            self.assertEqual(self.kept(made()).metaObject().className(), kind, "the style sheet and pop.py go by it")
        self.assertEqual(self.kept(plain_buttons.QPushButton(text=TOM)).text(), TOM)

    def test_it_is_drawn_as_written(self):
        ours, qts = self.kept(plain_buttons.QPushButton(TOM)), self.kept(QtWidgets.QPushButton("Tom && Jerry"))
        without = self.kept(QtWidgets.QPushButton(TOM))
        for control in (ours, qts, without):
            control.resize(200, 40)
        self.assertEqual(ours.sizeHint(), qts.sizeHint())
        self.assertEqual(ours.grab().toImage(), qts.grab().toImage())
        self.assertNotEqual(ours.grab().toImage(), without.grab().toImage(), "Qt's own leaves the & out")

    def test_the_apps_own_helpers(self):
        for control in (self.kept(button(TOM, None)), self.kept(Collapsible(TOM, QWidget())).header):
            self.assertEqual(control.text(), TOM)
            self.assertTrue(control.shortcut().isEmpty())
        row = self.kept(SettingRow("Looks & sound", "", Toggle("Looks & sound")))
        self.assertEqual(shortcut_marks(row), [])

    def test_a_menus_rows(self):
        menu = self.kept(PopMenu())
        chosen = []
        menu.addAction(TOM, lambda: chosen.append(TOM))
        menu.addAction("<b>Bold & co</b>")
        menu._rebuild_if_needed()
        self.assertEqual([row.words.text() for row in menu.rows], [TOM, "<b>Bold & co</b>"])
        self.assertEqual([row.accessibleName() for row in menu.rows], [TOM, "<b>Bold & co</b>"])
        self.assertEqual([row.toolTip() for row in menu.rows], ["", ""], "Qt's own copy of the words is no tip")
        self.assertIsNotNone(menu.trigger_text(TOM))
        self.assertEqual(chosen, [TOM])

    def test_nothing_in_the_app_takes_qts_own_buttons(self):
        for path in APP.rglob("*.py"):
            if path.name == "plain_buttons.py":
                continue
            for node in ast.walk(ast.parse(path.read_text("utf-8"))):
                names = ([item.name for item in node.names] if isinstance(node, ast.ImportFrom)
                         and (node.module or "").startswith("PySide6") else
                         [node.attr] if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                         and node.value.id == "QtWidgets" else [])
                self.assertFalse(set(names) & set(KINDS), f"{path.name}: take it from plain_buttons")


if __name__ == "__main__":
    unittest.main()
