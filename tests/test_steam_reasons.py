"""SteamCMD failures and low free space are said plainly (0.4.8: the laptop only saw an error)."""

import unittest
from collections import namedtuple
from unittest.mock import patch

from sharever_connect.server_preparation import GIB, PrepareError, _require_space, space_text, steam_reason

Usage = namedtuple("Usage", "total used free")


class SpaceTests(unittest.TestCase):
    def test_the_drive_what_is_needed_and_what_is_free(self):
        text = space_text("C:\\Users\\me\\Sharever", 36 * GIB, 3.2 * GIB)
        self.assertEqual(text, "Not enough free space on C:. The ARK server needs about 36 GB (server 22 GB + "
                               "download 10 GB + 4 GB room for saves and updates), and 3.2 GB is free. Free up "
                               "space, or choose another drive under Get this PC ready on Worlds. (code P01)")

    def test_require_space_says_it_with_numbers(self):
        with patch("shutil.disk_usage", return_value=Usage(0, 0, 2 * GIB)):
            with self.assertRaises(PrepareError) as raised:
                _require_space("D:\\Games", 40 * GIB)
        self.assertIn("needs about 40 GB", str(raised.exception))
        self.assertIn("on D:", str(raised.exception))
        self.assertIn("2.0 GB is free", str(raised.exception))


class SteamReasonTests(unittest.TestCase):
    def reason(self, *lines, free=None, needed=None):
        with patch("shutil.disk_usage", return_value=Usage(0, 0, free if free is not None else 500 * GIB)):
            return steam_reason(lines, "C:\\Sharever" if needed or free is not None else None, needed)

    def test_each_kind_of_failure_has_its_plain_reason(self):
        cases = {
            "space": ["Error! App '376030' state is 0x202 after update job."],
            "locked": ["ERROR! Failed to install app '376030' (Disk write failure)"],
            "steam": ["ERROR! Failed to install app '376030' (No subscription)"],
            "network": ["ERROR! Download item 731604991 failed (Timeout)."],
        }
        for kind, lines in cases.items():
            with self.subTest(kind=kind):
                found, text = self.reason(*lines)
                self.assertEqual(found, kind)
                self.assertTrue(text)

    def test_low_space_wins_whatever_steam_printed(self):
        found, text = self.reason("ERROR! Failed to install app '376030' (Timeout)", free=1 * GIB, needed=40 * GIB)
        self.assertEqual(found, "space")
        self.assertIn("needs about 40 GB", text)
        self.assertIn("1.0 GB is free", text)

    def test_an_unknown_failure_has_no_made_up_reason(self):
        self.assertEqual(self.reason("ERROR! Something new happened"), (None, ""))


if __name__ == "__main__":
    unittest.main()


class SeedAndDriveTests(unittest.TestCase):
    """0.4.9 laptop: server files already on this PC are found and copied, and a full drive is said with
    numbers, with every drive offered right there."""

    def test_an_existing_public_server_is_the_seed_and_is_copied_read_only(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace as NS
        from sharever_connect.game_discovery import ASE_SERVER
        from sharever_connect.server_preparation import _copy_seed, seed_source
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        seed = base / "arkserver"
        (seed / "steamapps").mkdir(parents=True)
        (seed / "steamapps" / f"appmanifest_{ASE_SERVER}.acf").write_text("manifest")
        (seed / "ShooterGame" / "Binaries").mkdir(parents=True)
        (seed / "ShooterGame" / "Binaries" / "server.exe").write_bytes(b"x" * 100)
        found = NS(installations=(
            NS(kind="client", app_id="346110", branch="public", root=base / "client"),
            NS(kind="existing server", app_id=ASE_SERVER, branch="beta", root=base / "beta"),
            NS(kind="existing server", app_id=ASE_SERVER, branch="public", root=seed)))
        self.assertEqual(seed_source(found), seed)
        self.assertIsNone(seed_source(NS(installations=())))
        server = base / "managed" / "server"
        server.mkdir(parents=True)
        steps = []
        with self.assertLogs("sharever_connect.server_preparation", "INFO") as logs:
            total = _copy_seed(seed, server, __import__('threading').Event(), steps.append)
        self.assertEqual(total, 108)
        self.assertEqual((server / "ShooterGame" / "Binaries" / "server.exe").read_bytes(), b"x" * 100)
        self.assertTrue((seed / "ShooterGame" / "Binaries" / "server.exe").is_file())   # the source stays
        self.assertIn("code P10", logs.output[0])
        self.assertEqual(steps[-1].done, steps[-1].total)

    def test_every_drive_is_offered_with_its_free_space(self):
        from pathlib import Path
        from types import SimpleNamespace as NS
        from sharever_connect.views.state import PreparationModel as PreparationState
        state = PreparationState.__new__(PreparationState)
        state.jobs = NS(inventory=None, root=Path("C:/x"))
        free = {"C:\\": 46 * GIB, "D:\\": 300 * GIB}
        with patch("sharever_connect.game_discovery.local_drives", return_value=(Path("C:\\"), Path("D:\\"))), \
                patch("shutil.disk_usage", side_effect=lambda path: Usage(0, 0, free[str(path)])):
            choices = state.drive_choices()
        self.assertEqual([(str(folder), enough) for folder, _, enough in choices],
                         [("C:\\Sharever Connect Servers", True), ("D:\\Sharever Connect Servers", True)])
        with patch("sharever_connect.game_discovery.local_drives", return_value=(Path("C:\\"),)), \
                patch("shutil.disk_usage", return_value=Usage(0, 0, 30 * GIB)):
            self.assertFalse(state.drive_choices()[0][2])    # 30 GB: not enough for 36


class SeedCopyCleanupTests(unittest.TestCase):
    def test_a_stopped_copy_leaves_no_half_copy_and_the_source_untouched(self):
        import tempfile
        import threading
        from pathlib import Path
        from sharever_connect.preparation_io import PrepareCancelled
        from sharever_connect.server_preparation import _copy_seed
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        seed = base / "arkserver"
        for index in range(5):
            (seed / f"part{index}").mkdir(parents=True)
            (seed / f"part{index}" / "file.bin").write_bytes(b"y" * 10)
        server = base / "managed" / "server"
        server.mkdir(parents=True)
        cancel = threading.Event()
        steps = []

        def report(step):
            steps.append(step)
            if len(steps) == 2:
                cancel.set()                     # stopped halfway

        with self.assertRaises(PrepareCancelled), self.assertLogs("sharever_connect.server_preparation", "INFO"):
            _copy_seed(seed, server, cancel, report)
        self.assertEqual(list(server.iterdir()), [])
        self.assertEqual(len(list(seed.rglob("file.bin"))), 5)
