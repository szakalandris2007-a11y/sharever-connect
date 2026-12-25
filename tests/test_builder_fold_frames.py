"""A row of the Builder's pack opens and closes with nothing holding the UI thread for more than 8 ms while it moves,
with 40 mods in the pack and facts arriving in the middle (the frame watchdog, as in test_frame_watchdog)."""

import gc
import os
import unittest
from unittest import mock

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from sharever_connect import frame_clock
from sharever_connect.frame_watchdog import FrameWatchdog
from sharever_connect.mods_api import Claim, Research
from tests import test_builder_rows as made
from tests.test_frame_watchdog import run_motion

SINGLE_SHOT = QTimer.singleShot   # the real one: the Builder's other tests run without it


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM", "").split(":")[0] == "offscreen", "offscreen Qt only")
class BuilderFoldFrames(made.RowsCase):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(QTimer, "singleShot", SINGLE_SHOT))

    def test_no_stall_while_a_row_opens_and_closes_among_40(self):
        panel = self.panel(made.pack_of(40), (made.warning("compatibility", made.mod(3)),))
        self.shown(panel)
        rows = self.rows(panel)
        gc.collect()
        gc.freeze()
        self.addCleanup(gc.unfreeze)
        clock = frame_clock.clock()
        dog = FrameWatchdog(QApplication.instance(), lambda: bool(clock.running), sample=True,
                            frame_objects=[clock.timer])
        self.addCleanup(dog.close)
        found = Research("mod", (Claim("It needs a restart.", made.sources(made.mod(5), 1)),), False, "x", False, 5)

        def arrives():
            rows[5].show_research(found)

        for row, during in ((rows[3], ()), (rows[5], (arrives,)), (rows[3], ()), (rows[7], ())):
            run_motion(dog, row.header.clicked.emit, during=during)
        self.assertEqual([row.expanded for row in (rows[3], rows[5], rows[7])], [False, True, True])
        self.assertEqual(rows[5].count_label.text(), "2 notes")
        self.assertEqual(dog.stalls, [], "\n".join(repr(stall) for stall in dog.stalls))


if __name__ == "__main__":
    unittest.main()
