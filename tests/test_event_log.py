"""What Connect notes when something goes wrong is kept, whichever part of it says so, and goes along with a report."""

import logging
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sharever_connect import event_log

ROOT = Path(event_log.__file__).parent.parent


class Kept(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        kept = mock.patch.object(event_log, "_installed", None)
        kept.start()
        self.addCleanup(kept.stop)
        handler = event_log.install(self.folder)

        def away():
            for name in event_log.LOGGERS:
                logging.getLogger(name).removeHandler(handler)
            handler.close()
        self.addCleanup(away)

    def test_every_modules_own_log_is_kept(self):
        """26 Dec: 18 modules logged under a name the file didn't take, so a report never said that a Mods action had
        failed, or where."""
        named = {}
        for package in ("sharever_connect", "sharever_network"):
            for path in (ROOT / package).rglob("*.py"):
                for name in re.findall(r"getLogger\(([^)]*)\)", path.read_text(encoding="utf-8")):
                    if name.strip("\"'") != name:
                        named.setdefault(name.strip("\"'"), path.name)
        self.assertGreater(len(named), 30)
        for name, module in named.items():
            with self.subTest(module):
                self.assertIn(name.split(".")[0], event_log.LOGGERS)

    def test_a_failure_of_any_part_goes_along_with_a_report(self):
        for name in ("sharever.own_pictures", "sharever_connect.report_client", "sharever_network.client"):
            logging.getLogger(name).warning("It broke at someone@example.com")
        self.assertEqual([line[12:] for line in event_log.recent_problems(self.folder)],
                         ["own_pictures: It broke at [email]", "report_client: It broke at [email]",
                          "client: It broke at [email]"])

    def test_one_that_came_again_and_again_leaves_room_for_the_others(self):
        logging.getLogger("sharever.mods_page").warning("A Mods action failed")
        for _ in range(200):
            logging.getLogger("sharever.social").warning("Sharever social call failed: network")
        self.assertEqual([line[12:] for line in event_log.recent_problems(self.folder)],
                         ["mods_page: A Mods action failed", "social: Sharever social call failed: network (200 times)"])
        for number in range(40):
            logging.getLogger("sharever.social").warning("Failed %s", number)
        self.assertEqual(len(event_log.recent_problems(self.folder)), 30)


if __name__ == "__main__":
    unittest.main()
