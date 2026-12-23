import ctypes
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import psutil
from PySide6.QtCore import QLockFile, QProcess, QProcessEnvironment, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from sharever_connect import __main__ as entry
from sharever_connect.components import TOKENS, apply_theme
from sharever_connect.local import Diagnostics, Event, Paths, Preferences, PreferencesStore, StateError
from sharever_connect.window import HostActivity, MainWindow
from sharever_connect.views.common import SETTINGS

# These checks need the real Windows desktop: a native window, focus and the notification area.
# Under QT_QPA_PLATFORM=offscreen there is no tray, so closing the window opens a modal
# "Connect needs to stay open" dialog that nobody can answer and the run would hang.
NATIVE = os.name == "nt" and os.environ.get("QT_QPA_PLATFORM", "windows").split(":")[0] == "windows"


class LocalStateTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.paths = Paths(Path(scratch))
        self.paths.create()
        self.store = PreferencesStore(self.paths.state / "preferences.json")

    def test_round_trip_preferences(self):
        self.assertEqual(self.store.load(), Preferences())
        changed = Preferences(reduce_motion=True, keep_in_tray=False)
        self.store.save(changed)
        self.assertEqual(PreferencesStore(self.store.path).load(), changed)
        self.assertEqual(json.loads(self.store.path.read_text())["version"], 1)

    def test_invalid_or_future_state_is_preserved(self):
        for data in (b"{", b'{"version":2,"preferences":{}}',
                     b'{"version":1,"preferences":{"reduce_motion":"false"}}'):
            with self.subTest(data=data):
                self.store.path.write_bytes(data)
                with self.assertRaises(StateError):
                    self.store.load()
                self.assertEqual(self.store.path.read_bytes(), data)

    def test_logs_accept_only_structured_events(self):
        log_file = self.paths.logs / "connect.jsonl"
        log = Diagnostics(log_file)
        try:
            log.record(Event.STATE_READ_FAILED)
            with self.assertRaises(TypeError):
                log.record("sensitive raw data")
        finally:
            log.close()
        record = json.loads(log_file.read_text())
        self.assertEqual(set(record), {"at", "event"})
        self.assertEqual(record["event"], "preferences_read_failed")


@unittest.skipUnless(NATIVE, "Windows native UI checks (needs the Windows desktop, not offscreen)")
class WindowsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        apply_theme(cls.app)

    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.paths = Paths(Path(scratch))
        self.paths.create()
        self.store = PreferencesStore(self.paths.state / "preferences.json")
        self.log = Diagnostics(self.paths.logs / "test.jsonl")
        self.addCleanup(self.log.close)
        self.host = HostActivity.IDLE
        self.window = MainWindow(self.store, self.log, lambda: self.host)
        self.addCleanup(self.dispose_window)
        self.window.show()
        self.window.activateWindow()
        QTest.qWait(60)

    def dispose_window(self):
        self.window.tray.hide()
        self.window.hide()
        self.window.deleteLater()
        QTest.qWait(10)

    def test_native_client_size_and_resize_all_views(self):
        window = self.window
        self.assertEqual(self.app.platformName(), "windows")
        hwnd = ctypes.c_void_p(int(window.winId()))
        style = ctypes.windll.user32.GetWindowLongW(hwnd, -16)
        self.assertEqual(style & 0x00CF0000, 0x00CF0000)
        area = window.screen().availableGeometry()
        default = TOKENS["desktop"]["defaultWindow"]
        self.assertEqual(window.size().toTuple(), (max(820, min(default[0], area.width())),
                                                   max(560, min(default[1], area.height()))))
        self.assertEqual(window.minimumSize().toTuple(), (820, 560))
        self.assertGreaterEqual(window.devicePixelRatioF(), 1)
        if expected := os.environ.get("SHAREVER_TEST_DPR"):
            self.assertAlmostEqual(window.devicePixelRatioF(), float(expected), places=2)
        for width, height in ((1080, 720), (820, 560), (1280, 800)):
            window.resize(width, height)
            self.assertEqual(window.size().toTuple(), (width, height))
            for index in range(5):
                window.open_view(index)
                self.app.processEvents()
                scroll = window.stack.currentWidget()
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                self.assertLessEqual(scroll.widget().minimumWidth(), scroll.viewport().width())
            self.assertEqual(window.sidebar.width(), 68 if width < 940 else 224)

    def test_mouse_first_with_the_shortcuts_kept(self):
        window = self.window
        self.assertTrue(QTest.qWaitForWindowActive(window))
        # No keyboard navigation (the owner, build11): the sidebar takes no Tab; its shortcuts still work.
        self.assertTrue(all(item.focusPolicy() == Qt.FocusPolicy.NoFocus for item in window.nav.values()))
        QTest.mouseClick(window.nav[1], Qt.MouseButton.LeftButton)
        self.assertEqual(window.stack.currentIndex(), 1)
        QTest.keyClick(window, Qt.Key.Key_4, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(window.stack.currentIndex(), SETTINGS)  # Ctrl+N follows the sidebar order

    def test_tray_close_and_reopen(self):
        window = self.window
        self.assertTrue(window.tray_available(), "Windows notification area required")
        self.assertTrue(window.tray.isVisible())
        window.close()
        self.assertFalse(window.isVisible())
        self.assertFalse(window.quitting)
        next(action for action in window.tray_menu.actions() if action.text() == "Open Sharever Connect").trigger()
        self.assertTrue(window.isVisible())

    def test_unknown_or_active_host_blocks_exit(self):
        window = self.window
        window.change_preference("keep_in_tray", False)
        for activity in (HostActivity.ACTIVE, HostActivity.UNKNOWN):
            self.host = activity
            with patch("sharever_connect.window.Dialog") as notice:
                window.request_exit()
                notice.assert_called_once()
                # Without a notification area close() would ask again; never leave a modal dialog open.
                window.close()
            self.assertFalse(window.isVisible())
            self.assertFalse(window.quitting)
            window.restore_window()

    def test_preference_write_failure_reverts_control(self):
        self.window.open_view(3)
        control = self.window.preferences_controls["keep_in_tray"]
        with patch.object(self.store, "save", side_effect=StateError):
            control.click()
        self.assertTrue(control.isChecked())
        self.assertTrue(self.window.state_error.isVisible())

    def test_idle_without_tray_exits(self):
        window = self.window
        with patch.object(window, "tray_available", return_value=False), patch.object(self.app, "quit") as quit_app:
            window.close()
            quit_app.assert_called_once()
        self.assertFalse(window.isVisible())
        self.assertTrue(window.quitting)


@unittest.skipUnless(NATIVE, "Windows local activation check (needs the Windows desktop, not offscreen)")
class WindowsStartupTests(unittest.TestCase):
    def test_launch_duplicate_activates_existing_instance(self):
        app = QApplication.instance() or QApplication([])
        self.assertEqual(app.platformName(), "windows")
        scratch = self.enterContext(TemporaryDirectory())
        paths = Paths(Path(scratch) / "Sharever/Connect")
        paths.create()
        PreferencesStore(paths.state / "preferences.json").save(Preferences(keep_in_tray=False))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("LOCALAPPDATA", scratch)
        log_file = Path(scratch) / "Sharever/Connect/logs/connect.jsonl"
        first = self.launch(environment)
        for _ in range(160):
            if log_file.exists() and "app_started" in log_file.read_text():
                break
            QTest.qWait(25)
        else:
            self.fail(f"First instance did not start: {bytes(first.readAllStandardError())!r}")
        second = self.launch(environment)
        self.assertTrue(second.waitForFinished(4000))
        self.assertEqual(second.exitCode(), 0)
        for _ in range(80):
            if "app_activated" in log_file.read_text():
                break
            QTest.qWait(25)
        else:
            self.fail("Duplicate launch did not activate the existing window")
        self.assertEqual(first.state(), QProcess.ProcessState.Running)
        self.close_native_window(first.processId())
        self.assertTrue(first.waitForFinished(4000))
        self.assertEqual(first.exitCode(), 0)
        self.assertIn("app_exit", log_file.read_text())
        self.assertFalse((paths.runtime / "connect.lock").exists())

    def test_unresponsive_instance_shows_already_running_dialog(self):
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        scratch = self.enterContext(TemporaryDirectory())
        paths = Paths(Path(scratch) / "Sharever/Connect")
        paths.create()
        held = QLockFile(str(paths.runtime / "connect.lock"))
        self.assertTrue(held.tryLock(0))  # lock owner never answers activation
        self.addCleanup(held.unlock)
        with patch.object(entry, "dialog") as shown:
            self.assertEqual(entry.open_instance(paths), 1)
        shown.assert_called_once()
        self.assertEqual(shown.call_args.args[1], entry.ALREADY_RUNNING[0])

    def close_native_window(self, process_id):
        user = ctypes.windll.user32
        matched = []
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        # A virtual-environment python.exe is a launcher; the window belongs to its child process.
        owners = {process_id} | {child.pid for child in psutil.Process(process_id).children(recursive=True)}

        @callback_type
        def find(hwnd_value, unused):
            hwnd = ctypes.c_void_p(hwnd_value)
            owner = ctypes.c_ulong()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value in owners and user.IsWindowVisible(hwnd):
                matched.append(hwnd)
                return 0
            return 1

        user.EnumWindows(find, None)
        self.assertTrue(matched, "Application window was not found on the Windows desktop")
        self.assertTrue(user.PostMessageW(matched[0], 0x0010, 0, 0))  # WM_CLOSE

    def launch(self, environment):
        process = QProcess()
        process.setProcessEnvironment(environment)
        self.addCleanup(self.stop, process)
        process.start(sys.executable, ["-B", "-m", "sharever_connect"])
        self.assertTrue(process.waitForStarted(4000))
        return process

    @staticmethod
    def stop(process):
        if process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
            process.waitForFinished(4000)
