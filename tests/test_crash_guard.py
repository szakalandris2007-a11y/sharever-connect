"""crash_guard: an error in one part is logged and shown calmly, and Connect keeps running."""

import logging
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal, qWarning

from sharever_connect import crash_guard
from sharever_connect.components import BrokenPart
from sharever_connect.views.common import HOME, SETTINGS
from tests.test_settings_crash import Base


class Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


class Emitter(QObject):
    fired = Signal()


class GuardTests(Base):
    def setUp(self):
        self.guard = crash_guard.CrashGuard()
        self.capture = Capture()
        crash_guard.log.addHandler(self.capture)
        self.addCleanup(crash_guard.log.removeHandler, self.capture)
        self.notes = []
        self.guard.install()
        self.addCleanup(self.guard.uninstall)
        self.guard.notify = lambda title, body: self.notes.append((title, body))

    def messages(self):
        return [record.getMessage() for record in self.capture.records]

    def test_an_error_in_a_slot_is_logged_with_its_trace_and_shown_once(self):
        emitter = Emitter()

        def broken():
            raise ValueError("odd data")

        emitter.fired.connect(broken)
        emitter.fired.emit()
        emitter.fired.emit()
        self.pump()
        self.assertEqual(self.guard.errors, 2)
        self.assertTrue(any("ValueError: odd data" in text and "X00" in text for text in self.messages()))
        self.assertTrue(any(record.exc_info for record in self.capture.records))
        self.assertEqual(len(self.notes), 1, "two errors close together give one note")
        self.assertEqual(self.notes[0][0], crash_guard.NOTICE_TITLE)

    def test_an_error_in_a_thread_is_logged_and_shown_on_the_window_thread(self):
        def work():
            raise RuntimeError("background")

        thread = threading.Thread(target=work, name="worker")
        thread.start()
        thread.join()
        self.pump(6)
        self.assertTrue(any("in worker" in text and "RuntimeError" in text for text in self.messages()))
        self.assertEqual(len(self.notes), 1)

    def test_qt_warnings_are_logged_a_few_times_each(self):
        for _ in range(10):
            qWarning("the same warning")
        same = [text for text in self.messages() if "the same warning" in text]
        self.assertEqual(len(same), crash_guard.QT_REPEAT)

    def test_a_failing_note_never_raises(self):
        self.guard.notify = lambda *_: 1 / 0
        self.guard._show("ValueError")

    def test_guarded_returns_the_fallback_and_logs(self):
        result = crash_guard.guarded("A part", lambda: 1 / 0, lambda: "fallback")
        self.assertEqual(result, "fallback")
        self.assertTrue(any("A part couldn't load" in text and "X05" in text for text in self.messages()))
        self.assertEqual(crash_guard.guarded("A part", lambda: "fine"), "fine")


class CrashFileTests(unittest.TestCase):
    def test_a_hard_crash_is_noticed_at_the_next_start(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        path = folder / crash_guard.CRASH_FILE
        path.write_text(f"{crash_guard.MARK} 2026-12-14 08:00:00\n", encoding="utf-8")
        self.assertFalse(crash_guard._last_session_crashed(path))
        path.write_text(f"{crash_guard.MARK} 2026-12-14 08:00:00\nWindows fatal exception: stack overflow\n",
                        encoding="utf-8")
        self.assertTrue(crash_guard._last_session_crashed(path))

    def test_install_writes_a_start_mark_and_uninstall_closes_the_file(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        guard = crash_guard.CrashGuard().install(folder)
        try:
            self.assertIn(crash_guard.MARK, (folder / crash_guard.CRASH_FILE).read_text(encoding="utf-8"))
        finally:
            guard.uninstall()
        self.assertIsNone(guard.crash_file)


class BrokenPartsTests(Base):
    def test_a_page_that_fails_to_build_shows_a_note_and_the_app_still_starts(self):
        with patch("sharever_connect.window.HomeView", side_effect=RuntimeError("broken page")):
            window = self.window()
        home = window.views[HOME]
        self.assertTrue(home.findChildren(BrokenPart))
        window.open_view(SETTINGS)
        window.open_view(HOME)
        self.pump(6)
        home.refresh()   # anything asked of a broken page does nothing
        window.hide()

    def test_one_failing_summary_leaves_the_others(self):
        window = self.window()
        settings = window.views[SETTINGS]
        with patch.object(window.ctx.preparation, "free_bytes_shown", side_effect=OSError("disk gone"), create=True):
            settings.refresh_summaries()
        groups = settings.groups
        self.assertEqual(groups["Storage and games"].summary.text(), "")
        self.assertTrue(groups["About and removal"].summary.text())
        window.hide()

    def test_a_group_that_fails_to_build_shows_a_note(self):
        real = __import__("sharever_connect.views.settings", fromlist=["FoldCard"]).FoldCard
        calls = {"n": 0}

        def flaky(glyph, title, rows=(), extra=None, **kwargs):
            calls["n"] += 1
            if title == "Notifications" and not any(isinstance(row, BrokenPart) for row in rows):
                raise RuntimeError("broken group")
            return real(glyph, title, rows=rows, extra=extra, **kwargs)

        with patch("sharever_connect.views.settings.FoldCard", side_effect=flaky):
            window = self.window()
        group = window.views[SETTINGS].groups["Notifications"]
        self.assertTrue(group.findChildren(BrokenPart))
        window.hide()


if __name__ == "__main__":
    unittest.main()
