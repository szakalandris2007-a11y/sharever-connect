"""No first click waits for Python to load a part of Connect: every part a page imports at its first use is in
code_ahead's lists, or is loaded with the window anyway."""

import ast
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

import sharever_connect
from sharever_connect import code_ahead
from tests.test_b27_stuck import pump

ROOT = Path(sharever_connect.__file__).parent
APP = QApplication.instance() or QApplication([])


def first_uses():
    """{module of Connect's views: where it is imported} for every import inside a function of a page or the window."""
    found = {}
    for path in [*sorted((ROOT / "views").glob("*.py")), ROOT / "window.py"]:
        package = path.relative_to(ROOT).parts[:-1]
        for function in ast.walk(ast.parse(path.read_text("utf-8"))):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(function):
                if not isinstance(node, ast.ImportFrom) or not node.level:
                    continue
                base = package[:len(package) - node.level + 1]
                names = [node.module] if node.module else [alias.name for alias in node.names]
                for name in names:
                    module = ".".join((*base, name))
                    if module.startswith("views.") and (ROOT / f"{module.replace('.', '/')}.py").is_file():
                        found.setdefault(module, set()).add(path.name)
    return found


class CodeAheadTests(unittest.TestCase):
    def test_every_part_a_page_loads_at_its_first_use_is_loaded_ahead(self):
        # In a Python of its own: here the other tests have loaded everything already.
        names = sorted(first_uses())
        self.assertGreater(len(names), 40)
        code = ("import sys, importlib; import sharever_connect.window; from sharever_connect import code_ahead as a; "
                "a.load(a.WITH_THE_WINDOW + a.WHILE_NOTHING_MOVES); "
                "print(' '.join(n for n in sys.argv[1:] if 'sharever_connect.' + n not in sys.modules))")
        done = subprocess.run([sys.executable, "-c", code, *names], capture_output=True, text=True, timeout=120,
                              cwd=ROOT.parent, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertEqual(done.stdout.split(), [], "add them to code_ahead")

    def test_every_name_in_the_lists_is_a_part_of_connect(self):
        names = code_ahead.WITH_THE_WINDOW + code_ahead.WHILE_NOTHING_MOVES
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertTrue((ROOT / f"{name.replace('.', '/')}.py").is_file(), name)

    def test_one_at_a_time_then_done_and_a_broken_one_stops_nothing(self):
        owner, loaded, done = QObject(), [], []

        def load(names):
            loaded.append(list(names))

        with mock.patch.object(code_ahead, "load", load):
            code_ahead.load_the_rest(owner, lambda: done.append(True), ("a", "b", "c"))
            self.assertTrue(pump(lambda: done))
        self.assertEqual(loaded, [["a"], ["b"], ["c"]])
        with self.assertLogs("sharever_connect", "WARNING"):
            code_ahead.load(["no_such_part"])


if __name__ == "__main__":
    unittest.main()
