"""build26's test by the owner: a click on a settings category raised
``ModsView.render() takes 1 positional argument but 5 were given``.

A page's own ``render`` stood in for Qt's ``QWidget.render`` and the slide that takes a picture of the page called
it. No widget of Connect may give a Qt method's name to something that can't be called the same way, the slide
asks for Qt's own method by name, and a slide that can't be made is simply left out. (The sliders that sat at
their left end after an import: tests/test_b27_sliders.py.)"""

import ast
import importlib
import inspect
import pkgutil
import sys
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import PySide6
from PySide6.QtCore import QObject, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QVBoxLayout, QWidget

import sharever_connect
from sharever_connect import components
from sharever_connect.mods_api import Settings
from sharever_connect.views import settings_editor as editor_module
from sharever_connect.views.settings_board import ALL, SIMPLE, SettingsEditor
from tests.test_mods_page import S_PLUS, Base

APP = QApplication.instance() or QApplication([])

# Qt's methods a page is asked for by name from code that knows nothing about the page (a slide, a fold, a
# picture of the page, the theme): nothing of a widget may carry one of these names, a method or a value.
CORE = {"render", "update", "show", "hide", "move", "resize", "close", "repaint", "grab", "size", "style", "rect",
        "pos", "width", "height", "geometry", "raise_", "lower", "setVisible", "isVisible", "setGeometry",
        "parentWidget", "mapTo", "mapFrom", "deleteLater", "setParent"}
STUBS = ("QtCore", "QtGui", "QtWidgets")


def qt_methods():
    """{Qt class name: {method: [(fewest, most) arguments, one pair per overload]}}, from PySide6's own stubs
    (this PySide6 gives no signatures at run time). {} where the stubs aren't installed."""
    table = {}
    for stub in STUBS:
        path = Path(PySide6.__file__).parent / f"{stub}.pyi"
        if not path.exists():
            return {}
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if not isinstance(node, ast.ClassDef):
                continue
            methods = table.setdefault(node.name, {})
            for item in node.body:
                if isinstance(item, ast.FunctionDef):
                    args = item.args
                    most = len(args.posonlyargs) + len(args.args) - 1
                    methods.setdefault(item.name, []).append((most - len(args.defaults), most))
    return table


def widget_classes():
    """Every QObject class Connect defines at the top of a module."""
    found = []
    for info in pkgutil.walk_packages(sharever_connect.__path__, "sharever_connect."):
        if info.name.endswith("__main__"):
            continue
        module = importlib.import_module(info.name)
        for value in vars(module).values():
            if (inspect.isclass(value) and value.__module__ == module.__name__ and issubclass(value, QObject)
                    and value not in found):
                found.append(value)
    return found


def shadowed_methods(cls, table):
    """The names ``cls`` itself defines that hide a Qt method of its Qt base and can't be called the way Qt's
    is: [(name, why)]."""
    wrong = []
    for name, member in vars(cls).items():
        if name.startswith("__"):
            continue
        overloads = next((table[base.__name__][name] for base in cls.__mro__
                          if base.__module__.startswith("PySide6") and name in table.get(base.__name__, {})), None)
        if overloads is None:
            if not table and name in CORE:   # no stubs to compare with: the core names are never reused
                wrong.append((name, "reuses a Qt method's name"))
            continue
        if isinstance(member, (staticmethod, classmethod)):
            member = member.__func__
        if not inspect.isfunction(member):
            wrong.append((name, f"a {type(member).__name__} where Qt has a method"))
            continue
        signature = inspect.signature(member)
        for fewest, most in overloads:
            try:
                for count in {fewest, most}:
                    signature.bind(None, *([0] * count))
            except TypeError:
                wrong.append((name, f"{signature} can't take Qt's {fewest} to {most} arguments"))
                break
    return wrong


def shadowing_values(cls):
    """The CORE names ``cls`` stores a value under (``self.size = label(...)``)."""
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(cls)))
    except (OSError, TypeError):
        return []
    return sorted({node.attr for node in ast.walk(tree)
                   if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)
                   and isinstance(node.value, ast.Name) and node.value.id == "self" and node.attr in CORE})


class NothingStandsInForQt(unittest.TestCase):
    def test_no_class_gives_a_qt_methods_name_to_something_called_another_way(self):
        table = qt_methods()
        wrong = [f"{cls.__module__}.{cls.__name__}.{name}: {why}"
                 for cls in widget_classes() for name, why in shadowed_methods(cls, table)]
        self.assertEqual(wrong, [], "rename these: Qt's method of that name is called on every widget")

    def test_no_widget_keeps_a_value_under_a_core_qt_methods_name(self):
        wrong = [f"{cls.__module__}.{cls.__name__}.{name}" for cls in widget_classes()
                 if issubclass(cls, QWidget) for name in shadowing_values(cls)]
        self.assertEqual(wrong, [])

    def test_the_scan_sees_every_part_of_connect(self):
        names = {f"{cls.__module__}.{cls.__name__}" for cls in widget_classes()}
        for name in ("sharever_connect.views.mods_page.ModsView", "sharever_connect.views.settings_board."
                     "SettingsEditor", "sharever_connect.components.SwapSlide", "sharever_connect.window.MainWindow"):
            self.assertIn(name, names)
        self.assertGreater(len(names), 200)

    def test_the_scan_catches_what_build26_shipped(self):
        class Page(QWidget):
            def render(self):   # build26's ModsView
                pass

            def update(self, *args):   # takes whatever Qt's takes: fine
                pass

            def paintEvent(self, event):   # noqa: N802 - Qt's own hook, called Qt's way
                pass

            def size(self, mod_id):
                pass

            @property
            def sender(self):
                return None

            def fill(self):
                self.close = None
                self.rows = []

        table = qt_methods()
        self.assertTrue(table, "PySide6's stubs are what the scan compares with")
        self.assertEqual(sorted(name for name, _why in shadowed_methods(Page, table)), ["render", "sender", "size"])
        self.assertEqual(sorted(name for name, _why in shadowed_methods(Page, {})),
                         ["render", "size", "update"], "without stubs the core names are simply never reused")
        self.assertEqual(shadowing_values(Page), ["close"])


class Shadowing(QWidget):
    """What build26 had between the settings editor and the window: a page with a ``render`` of its own."""

    def render(self):   # noqa: D102
        raise AssertionError("the slide called a page's own render")


class CategoryWithModsAlive(Base):
    """The crash itself: a profile's settings on the Mods page, a category clicked."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(components, "reduces_motion", lambda: False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.raised = []
        hook = mock.patch.object(sys, "excepthook", lambda *error: self.raised.append(error))
        hook.start()
        self.addCleanup(hook.stop)

    def in_window(self, widget, between=None):
        window = QMainWindow()
        backdrop = components.Backdrop()
        box = QVBoxLayout(backdrop)
        if between is not None:
            QVBoxLayout(between).addWidget(widget)
            box.addWidget(between)
        else:
            box.addWidget(widget)
        window.setCentralWidget(backdrop)
        window.resize(1280, 2400)   # no scroll area around the page here: tall enough that nothing is squeezed
        window.show()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        for _ in range(4):
            APP.processEvents()
        return window

    def profile_editor(self):
        made = self.api.save(name="Whole world", kind="world", mods=[S_PLUS],
                             settings=Settings("[ServerSettings]\nXPMultiplier=3.0\n", "", "Ragnarok"))
        self.view.model.load("mine")
        self.in_window(self.view)
        self.view.open_list(made)
        self.view.screen.show_part("settings")
        for _ in range(4):
            APP.processEvents()
        editor = self.view.screen.settings_card.editor
        self.assertIsInstance(editor, SettingsEditor)
        self.assertTrue(self.view.isAncestorOf(editor), "the Mods page is between the editor and the window")
        self.assertTrue(editor.isVisible())
        return editor

    def test_another_view_slides_in(self):
        editor = self.profile_editor()
        editor.show_view(ALL)   # its like raised TypeError in build26
        self.assertFalse(editor.folds_holder.isHidden())
        slide = components.SwapSlide.of(editor.body)
        self.assertTrue(slide.running, "and it still slides: the picture was taken through the Mods page")
        editor.show_view(SIMPLE)
        self.assertFalse(editor.simple.isHidden())
        self.assertEqual(self.raised, [])

    def test_a_real_click_on_a_category_raises_nothing(self):
        editor = self.profile_editor()
        editor.show_view(ALL)
        fold = next(iter(editor.folds.values()))[0]
        QTest.mouseClick(fold.header, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
        APP.processEvents()
        self.assertEqual(self.raised, [])
        self.assertTrue(fold.expanded)

    def test_the_slide_asks_for_qts_own_render_whatever_a_page_calls_its_own(self):
        editor = SettingsEditor("TheIsland", {"XPMultiplier": 3.0})
        self.in_window(editor, between=Shadowing())
        editor.show_view(ALL)
        self.assertTrue(components.SwapSlide.of(editor.body).running)
        self.assertEqual(self.raised, [])

    def test_a_slide_that_cannot_be_made_is_left_out(self):
        editor = SettingsEditor("TheIsland", {"XPMultiplier": 3.0})
        self.in_window(editor)
        slide = components.SwapSlide.of(editor.body)
        for broken in ("capture", "seen_area", "settle"):
            with self.subTest(broken=broken), self.assertLogs("sharever_connect.components", "ERROR"), \
                    mock.patch.object(components.SwapSlide, broken, side_effect=TypeError("no picture")):
                editor.show_view(ALL)
                self.assertFalse(editor.folds_holder.isHidden(), "the view opened all the same")
                self.assertFalse(slide.running)
                self.assertTrue(slide.isHidden(), "nothing is left over the page")
            editor.show_view(SIMPLE)
            slide.end()
        # A part that grows mid-slide is pictured again: that one can't raise into the frame either.
        editor.show_view(ALL)
        self.assertTrue(slide.running)
        slide.anchor = (slide.anchor[0], slide.anchor[1] + slide.anchor[1])
        with self.assertLogs("sharever_connect.components", "ERROR"), \
                mock.patch.object(components.SwapSlide, "capture", side_effect=TypeError("no picture")):
            slide._step(0.5)
        self.assertFalse(slide.running)
        self.assertEqual(self.raised, [])


class NewNamesStillWork(unittest.TestCase):
    """The renamed methods are the ones the pages call (a missed call would now reach Qt's method instead)."""

    def test_no_call_is_left_to_a_renamed_method(self):
        root = Path(editor_module.__file__).parent
        left = []
        for path in sorted(root.glob("*.py")):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if ".render()" in code or ".render(force" in code or "connect(self.render)" in code:
                    left.append(f"{path.name}:{number}")
        self.assertEqual(left, [], "QWidget.render takes a target: these would raise")


if __name__ == "__main__":
    unittest.main()
