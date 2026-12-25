"""Settings, Server storage: Open folder and Change…. Change… always answers: while Connect works on the server files it
asks, stops that and then shows the drives. Temporary folders only; no download runs. The move itself: test_storage_move."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QPushButton

from sharever_connect.server_preparation import CHECK_FREE, GIB, MIN_FREE
from sharever_connect.views import settings, state
from tests.test_b27_stuck import FolderCase, pump


class ChangeStorageTests(FolderCase):
    def setUp(self):
        super().setUp()
        self.old = self.jobs.root
        self.shown = []   # the title of every window, in order

    def answers(self, *answers):
        """Each window that opens gets the next of ``answers``: True, False, or the drive button to press."""
        left = list(answers)

        def run(dialog):
            self.shown.append(dialog.heading.text())
            answer = left.pop(0)
            if isinstance(answer, str):
                buttons = lambda: [b for b in dialog.findChildren(QPushButton) if b.text().startswith(answer)]  # noqa: E731
                self.assertTrue(pump(buttons), answer)
                buttons()[0].click()
                return 2
            return dialog.DialogCode.Accepted if answer else dialog.DialogCode.Rejected

        self.enterContext(patch.object(state.Dialog, "exec", run))
        return left

    def drives(self, *folders):
        return patch.object(self.model, "drive_choices", return_value=[(folder, 400 * GIB, True) for folder in folders])

    def test_a_drive_is_picked_and_kept(self):
        self.answers("Use ")
        with self.drives(self.home) as asked:
            self.model.choose_storage(None)
        self.assertEqual(self.jobs.root, self.home)
        self.assertEqual(asked.call_args.args, (MIN_FREE, self.old), "all of the files, on another drive")
        self.assertIn(str(self.home).replace("\\", "\\\\"), self.jobs.settings_path.read_text(encoding="utf-8"))

    def test_cancel_leaves_everything(self):
        self.answers(False)
        with self.drives(self.home):
            self.model.choose_storage(None)
        self.assertEqual(self.jobs.root, self.old)

    def test_during_a_download_it_asks_stops_it_and_then_shows_the_drives(self):
        left = self.answers(True, "Use ")
        self.jobs.busy = True
        with self.drives(self.home):
            self.model.choose_storage(None)
            self.assertEqual(self.shown[0], "Stop the download first?")
            self.assertTrue(self.jobs.cancel.is_set())
            self.assertEqual((self.jobs.root, len(left)), (self.old, 1), "no drive while the download still ends")
            self.model._finished(None, "The download was cancelled.")
            self.assertTrue(pump(lambda: not left))
        self.assertEqual(self.jobs.root, self.home)
        self.assertIsNone(self.model._choose_next)

    def test_a_check_is_called_a_check_and_no_leaves_it_running(self):
        self.answers(False)
        self.jobs.busy = self.model.checking = True
        self.model._build_before = None
        self.model.choose_storage(None)
        self.assertEqual(self.shown[0], "Stop the check first?")
        self.assertFalse(self.jobs.cancel.is_set())
        self.model._finished(SimpleNamespace(build=None), "")
        pump(lambda: False, 0.05)
        self.assertEqual((len(self.shown), self.jobs.root), (1, self.old), "nobody asked for a drive")

    def test_a_download_that_ended_meanwhile_goes_straight_to_the_drives(self):
        def ended(*_args, **_more):
            self.jobs.busy = False
            return True

        self.jobs.busy = True
        self.answers("Use ")
        with patch.object(state, "confirm", ended), self.drives(self.home):
            self.model.choose_storage(None)
        self.assertEqual(self.jobs.root, self.home)
        self.assertFalse(self.jobs.cancel.is_set())

    def test_nothing_opens_while_connect_closes(self):
        self.answers(True)
        self.jobs.busy = True
        self.model.choose_storage(None)
        self.jobs.closed = True
        self.model._finished(None, "The download was cancelled.")
        pump(lambda: False, 0.05)
        self.assertEqual(len(self.shown), 1)

    def test_it_says_what_stays_where(self):
        world = SimpleNamespace(install=str(self.old))
        hosting = SimpleNamespace(engine=SimpleNamespace(worlds={"a": world}))
        self.assertIn("stay in the folder you use now", self.model.stays_text(hosting))
        world.install = str(self.home)
        self.assertNotIn("orlds", self.model.stays_text(hosting), "no world in the folder used now")

    def test_the_drive_used_now_is_no_other_drive(self):
        here = Path(self.old.anchor)
        with patch("sharever_connect.game_discovery.local_drives", return_value=(here,)):
            self.assertEqual(self.model.drive_choices(GIB, self.old), [])
            self.assertEqual(len(self.model.drive_choices(GIB)), 1)

    def test_server_files_from_before_need_room_for_changes_only(self):
        other = Path("/other") if self.old.anchor == "/" else Path("Q:/")
        away = SimpleNamespace(anchor=str(other / "x"))
        room = SimpleNamespace(free=CHECK_FREE + GIB)
        with patch("sharever_connect.game_discovery.local_drives", return_value=(Path(self.old.anchor),)), \
                patch.object(state.shutil, "disk_usage", return_value=room):
            self.assertFalse(self.model.drive_choices(MIN_FREE, away)[0][2])
            with patch.object(state, "installed_here", return_value=True):
                self.assertTrue(self.model.drive_choices(MIN_FREE, away)[0][2])


class OpenFolderTests(FolderCase):
    def open(self, opens=True, **more):
        says = Mock()
        with patch.object(state.QDesktopServices, "openUrl", return_value=opens) as opened, \
                patch.object(state, "dialog", says), patch.object(state, "drive_away", return_value=more.get("away", False)):
            self.model.open_storage(None)
        return opened.call_count, says.call_args.args[1] if says.called else ""

    def test_the_folder_opens_or_it_says_why_not(self):
        self.assertEqual(self.open(), (0, "The folder isn’t there yet"))
        self.assertEqual(self.open(away=True)[1][-15:], "isn’t connected")
        self.jobs.root.mkdir(parents=True)
        self.assertEqual(self.open(), (1, ""))
        self.assertEqual(self.open(opens=False), (1, "Windows couldn’t open the folder"))


class WordsTests(unittest.TestCase):
    def test_the_question_mark_says_what_delete_leaves(self):
        self.assertIn("worlds and saves stay", settings.STORAGE_WHY)


if __name__ == "__main__":
    unittest.main()
