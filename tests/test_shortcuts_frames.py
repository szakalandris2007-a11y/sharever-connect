"""F11 holds nothing up (build27): the frame watchdog's usual limit (8 ms) while a page changes and F11 is pressed.

A timing test: it needs a PC that isn't busy, like the other frame tests. On a 4K screen at 150 %, made up for Qt's
offscreen platform (a child process), so the window is laid out at its real size."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from sharever_connect.views.common import HELP, HOME, WORLDS
from tests import test_frame_watchdog as watch
from tests.test_shortcuts import NORMAL, ROOT, SCREENS, Keys

CHILD = "SHAREVER_KEYS_FRAMES_CHILD"


class FullScreenFrameTests(Keys):
    watchdog = watch.FrameWatchdogTests.watchdog

    def test_f11_ten_times_while_pages_change(self):
        if not os.environ.get(CHILD):
            folder = tempfile.mkdtemp(dir=ROOT)
            self.addCleanup(__import__("shutil").rmtree, folder, True)
            screens = Path(folder, "screens.json")
            screens.write_text(json.dumps({"screens": SCREENS[:1]}), encoding="utf-8")
            env = dict(os.environ, **{CHILD: "1"},
                       QT_QPA_PLATFORM="offscreen:configfile=" + os.path.relpath(screens).replace(os.sep, "/"))
            child = subprocess.run([sys.executable, "-m", "unittest", "tests.test_shortcuts_frames"], env=env,
                                   capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
            self.assertEqual(child.returncode, 0, child.stderr[-3000:])
            self.assertNotIn("skipped", child.stderr)
            return
        window = self.app_window()
        QTest.qWait(4000)   # every page is laid out ahead meanwhile, as in Connect
        QTest.keyClick(window, Qt.Key.Key_F11)   # the three buttons in the top bar are made once
        QTest.keyClick(window, Qt.Key.Key_F11)
        QTest.qWait(400)
        dog = self.watchdog()
        for page in (WORLDS, HOME, HELP) * 3 + (WORLDS,):   # ten changes, ten presses
            watch.run_motion(dog, lambda p=page: window.open_view(p),
                             during=[lambda: QTest.keyClick(window, Qt.Key.Key_F11)])
        self.assertEqual(dog.stalls, [])
        self.assertFalse(window.isFullScreen())
        self.assertEqual(window.geometry(), NORMAL)


if __name__ == "__main__":
    unittest.main()
