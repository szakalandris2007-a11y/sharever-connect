"""Connect ends cleanly, also after an error in the middle of drawing (the two aborts of 23 December, build26).

Qt aborts the process when a picture goes while a painter on it is open. An error while drawing left just that
behind in the error's trace: Connect died at the next error (no quit at all), or at the end of a normal quit.
"""

import ast
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import closing, crash_guard
from sharever_connect.frame_clock import ClockAnimation, clock
from sharever_connect.painting import end_painters, ends_painters

ROOT = Path(__file__).resolve().parent.parent
APP = QApplication.instance() or QApplication([])
# These files belong to the mods pages and get the decorator with their own next change. Until then crash_guard
# ends their painters.
LATER = set()   # files still to do: none


def picture():
    image = QImage(20, 20, QImage.Format.Format_RGB32)
    image.fill(0)
    return image


class ChildProcess(unittest.TestCase):
    """The whole app, started and ended for real in a process of its own."""

    def run_app(self, trouble, how):
        home = self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True))
        result = subprocess.run([sys.executable, "-m", "tests.exit_child", home, trouble, how], cwd=ROOT,
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
                                stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        if result.returncode == 77:
            self.skipTest("Windows gives this session no desktop of its own")
        logs = Path(home) / "LOCALAPPDATA" / "Sharever" / "Connect" / "logs"
        self.crash = (logs / crash_guard.CRASH_FILE).read_text(encoding="utf-8")
        self.events = "".join(path.read_text(encoding="utf-8") for path in logs.glob("events*.jsonl"))
        self.crashed = crash_guard._last_session_crashed(logs / crash_guard.CRASH_FILE)
        return result

    def assert_clean(self, result, errors):
        said = f"{result.stdout}\n{result.stderr}\n{self.crash}"
        self.assertEqual(result.returncode, 0, said)
        self.assertIn("main returned 0", result.stdout, said)
        self.assertNotIn("Fatal", said)
        for text in (result.stderr, self.events):
            self.assertNotIn("QPaintDevice", text)
            self.assertNotIn("QThreadStorage", text)
            self.assertNotIn("active painter", text)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.crashed, "the next start would say the last session ended unexpectedly")
        self.assertEqual("a broken drawing" in self.events, errors, "the error itself is still logged")

    def test_a_plain_quit(self):
        self.assert_clean(self.run_app("none", "quit"), False)

    def test_a_drawing_that_failed_twice_then_a_quit_from_the_tray(self):
        self.assert_clean(self.run_app("drawing", "tray"), True)

    def test_a_drawing_that_failed_once_then_an_installer_closes_connect(self):
        """Without the fix this one aborts after main() has returned: a clean quit that ends as a crash."""
        self.assert_clean(self.run_app("once", "session"), True)

    def test_a_drawing_nobody_decorated_is_ended_by_the_guard(self):
        self.assert_clean(self.run_app("other", "tray"), True)


class PaintersEnd(unittest.TestCase):
    def test_a_painter_ends_before_the_error_goes_on(self):
        kept = {}

        @ends_painters
        def draw():
            image = picture()
            painter = kept["painter"] = QPainter(image)
            kept["image"] = image
            self.assertTrue(painter.isActive())
            raise ValueError("half way")

        with self.assertRaisesRegex(ValueError, "half way"):
            draw()
        self.assertFalse(kept["painter"].isActive())

    def test_painters_of_the_errors_behind_an_error_end_too(self):
        kept = []

        def inner():
            image = picture()
            painter = QPainter(image)
            kept.extend((image, painter))
            raise KeyError("first")

        def outer():
            try:
                inner()
            except KeyError as error:
                raise ValueError("second") from error

        try:
            outer()
        except ValueError as error:
            self.assertEqual(end_painters(error), 1)
            self.assertEqual(end_painters(error), 0)
        self.assertFalse(kept[1].isActive())

    def test_a_drawing_that_works_is_left_alone(self):
        @ends_painters
        def draw(value):
            """What it draws."""
            return value + 1

        self.assertEqual((draw(1), draw.__name__, draw.__doc__), (2, "draw", "What it draws."))

    def test_the_guard_ends_painters_and_lets_the_error_go(self):
        kept = []

        def draw():
            image = picture()
            painter = QPainter(image)
            kept.extend((image, painter))
            raise ValueError("half way")

        guard = crash_guard.CrashGuard()
        try:
            draw()
        except ValueError as error:
            with patch.object(sys, "last_value", error, create=True), \
                    patch.object(sys, "last_exc", error, create=True), \
                    patch.object(sys, "last_traceback", error.__traceback__, create=True), \
                    self.assertLogs("sharever_connect.crash", "ERROR"):
                guard.python_error(type(error), error, error.__traceback__)
                self.assertEqual((sys.last_exc, sys.last_value, sys.last_traceback), (None, None, None))
        self.assertFalse(kept[1].isActive())

    def test_a_guarded_part_that_fails_while_drawing_leaves_no_painter(self):
        kept = []

        def draw():
            image = picture()
            painter = QPainter(image)
            kept.extend((image, painter))
            raise ValueError("half way")

        with self.assertLogs("sharever_connect.crash", "ERROR"):
            self.assertEqual(crash_guard.guarded("A part", draw, lambda: "fallback"), "fallback")
        self.assertFalse(kept[1].isActive())

    def test_every_function_that_opens_a_painter_ends_it(self):
        missing, seen = [], 0
        for path in sorted((ROOT / "sharever_connect").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", ""))
                        == "QPainter"):
                    continue
                seen += 1
                owner = node
                while owner is not None and not isinstance(owner, ast.FunctionDef):
                    owner = parents.get(owner)
                marks = {getattr(mark, "id", "") for mark in getattr(owner, "decorator_list", ())}
                if "ends_painters" not in marks and path.name not in LATER:
                    missing.append(f"{path.name}:{node.lineno}")
        self.assertGreater(seen, 100)
        self.assertEqual(missing, [], "put @ends_painters on these (painting.py says why)")


class ClosingInOrder(unittest.TestCase):
    def test_a_part_that_fails_to_close_does_not_stop_the_others(self):
        closed = []

        def broken():
            closed.append("commands")
            raise OSError("disk gone")

        with self.assertLogs("sharever_connect.closing", "ERROR") as logged:
            closing.close_down(APP, [("commands", broken), ("hosting", lambda: closed.append("hosting")),
                                     ("the instance lock", lambda: closed.append("lock"))])
        self.assertEqual(closed, ["commands", "hosting", "lock"])
        self.assertIn("X06", logged.output[0])

    def test_nothing_shows_moves_or_ticks_once_the_parts_close(self):
        class Asks(QWidget):
            asked = 0

            def closeEvent(self, event):   # noqa: N802
                Asks.asked += 1
                event.ignore()

        window = Asks()
        self.addCleanup(window.deleteLater)
        timer = QTimer(window)
        timer.start(10)
        window.show()
        motion = ClockAnimation(window)
        motion.setDuration(60_000)
        motion.setStartValue(0.0)
        motion.setEndValue(1.0)
        motion.start()
        self.assertTrue(clock().timer.isActive())
        seen = []
        closing.close_down(APP, [("hosting", lambda: seen.append(
            (window.isVisible(), timer.isActive(), clock().timer.isActive(), list(clock().running))))])
        self.assertEqual(seen, [(False, False, False, [])])
        self.assertEqual(Asks.asked, 0, "hidden, not closed: closing may ask, or go to the tray")

    def test_a_save_under_way_is_finished_before_connect_ends(self):
        from sharever_connect.hosting_panel import HostingJobs
        saved, started = [], threading.Event()

        def save():
            started.set()
            time.sleep(0.3)
            saved.append(True)

        from concurrent.futures import ThreadPoolExecutor
        jobs = MagicMock(crew_reader=None, assistant_reader=None, worker=ThreadPoolExecutor(max_workers=1))
        jobs.worker.submit(save)
        self.assertTrue(started.wait(5))
        after = []
        closing.close_down(APP, [("hosting", lambda: HostingJobs.close(jobs)),
                                 ("the instance lock", lambda: after.append(list(saved)))])
        self.assertEqual(after, [[True]], "the lock goes only after the save")
        jobs.network.close.assert_called_once_with()
        jobs.emergency_stop.assert_not_called()


if __name__ == "__main__":
    unittest.main()
