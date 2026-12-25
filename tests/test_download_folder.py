"""The "Download ARK server files?" window: Change… picks another drive or folder, and the folder, its free space and
whether it fits change together in the open window. Nothing is kept before Download. No download runs here."""

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect.components import Dialog, apply_theme
from sharever_connect.server_preparation import GIB, MIN_FREE, RECEIPT
from sharever_connect.views import state
from tests.test_ui import Preparation

APP = QApplication.instance() or QApplication([])


class DownloadFolderTests(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.jobs = Preparation(self.base / "first", False)
        self.jobs.start, self.jobs.save_paths, self.jobs.refresh = mock.Mock(), mock.Mock(), mock.Mock()
        self.enterContext(mock.patch.object(state, "windows_supported", return_value=True))
        self.free = {"first": 100 * GIB, "big": 400 * GIB, "small": 5 * GIB}
        self.enterContext(mock.patch.object(state, "free_at", lambda folder: next(
            (free for name, free in self.free.items() if name in folder.parts), None)))
        self.model = state.PreparationModel(self.jobs)
        self.addCleanup(self.model.deleteLater)
        self.model.scan = mock.Mock()
        self.pump(lambda: False, 0.02)

    def pump(self, ready, seconds=3):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not ready():
            APP.processEvents()
            time.sleep(0.003)
        return ready()

    def ask(self, play):
        """Press Download, with ``play(question)`` in the window's place; it returns the answer."""
        def run(dialog):
            self.assertIsInstance(dialog, state.DownloadQuestion)
            self.question = dialog
            return play(dialog)

        with mock.patch.object(Dialog, "exec", run):
            self.model.prepare(None)

    def change(self, question, folder):
        with mock.patch.object(self.model, "pick_folder", return_value=folder) as picked:
            question.change.click()
        self.assertEqual(picked.call_args.args[-1], question.needed)
        self.assertFalse(question.confirm_button.isEnabled(), "not before the new folder was looked at")
        self.assertIn("Checking", question.space.text())
        self.assertTrue(self.pump(lambda: "Checking" not in question.space.text()))

    def test_the_folder_its_space_and_whether_it_fits_change_together(self):
        def play(question):
            self.assertIn("100 GB free", question.space.text())
            self.assertTrue(question.confirm_button.isEnabled())
            small = self.base / "small"
            self.change(question, small)
            self.assertEqual(question.where.text(), f"Folder: {small}")
            self.assertIn("5.0 GB free", question.space.text())
            self.assertIn(state.size_text(MIN_FREE), question.space.text())
            self.assertFalse(question.confirm_button.isEnabled())
            self.change(question, self.base / "big")
            self.assertIn("400 GB free. That is enough.", question.space.text())
            self.assertTrue(question.confirm_button.isEnabled())
            self.jobs.save_paths.assert_not_called()
            return Dialog.DialogCode.Accepted

        self.ask(play)
        self.assertEqual(self.jobs.root, self.base / "big")
        self.jobs.save_paths.assert_called_once()
        self.jobs.start.assert_called_once()

    def test_cancel_keeps_the_folder_as_it_was(self):
        def play(question):
            self.change(question, self.base / "big")
            return Dialog.DialogCode.Rejected

        self.ask(play)
        self.assertEqual(self.jobs.root, self.base / "first")
        self.jobs.save_paths.assert_not_called()
        self.jobs.start.assert_not_called()

    def test_server_files_that_are_there_already_are_used_not_downloaded(self):
        there = self.base / "small"
        there.mkdir()
        (there / RECEIPT).write_text("{}")

        def play(question):
            self.change(question, there)
            self.assertIn("already", question.space.text())
            self.assertEqual((question.confirm_button.text(), question.confirm_button.isEnabled()),
                             ("Use this folder", True))
            return Dialog.DialogCode.Accepted

        self.ask(play)
        self.assertEqual(self.jobs.root, there)
        self.jobs.start.assert_not_called()
        self.model.scan.assert_called_once()

    def test_half_finished_files_are_looked_at_before_the_download_starts(self):
        (self.base / "big" / "server").mkdir(parents=True)

        def play(question):
            self.change(question, self.base / "big")
            return Dialog.DialogCode.Accepted

        inventory = self.jobs.inventory
        self.ask(play)
        self.jobs.start.assert_not_called()
        self.model._found(self.jobs.generation, inventory)
        self.jobs.start.assert_called_once()

    def test_every_drive_is_offered_and_a_full_one_cannot_be_picked(self):
        drives = [(self.base / "big", 400 * GIB, True), (self.base / "small", 5 * GIB, False)]
        seen = []

        def run(dialog):
            picks = lambda: [b for b in dialog.findChildren(QPushButton) if b.text().startswith("Use ")]
            self.assertTrue(self.pump(lambda: len(picks()) == 2))
            seen.extend((b.isEnabled(), "(not enough)" in b.text()) for b in picks())
            picks()[0].click()
            return 2

        with mock.patch.object(self.model, "drive_choices", return_value=drives), \
                mock.patch.object(Dialog, "exec", run):
            folder = self.model.pick_folder(None, "Title", "Detail", MIN_FREE)
        self.assertEqual((folder, seen), (self.base / "big", [(True, False), (False, True)]))

    def test_only_the_drive_with_the_most_room_is_red(self):
        def red(drives):
            found = []

            def run(dialog):
                picks = lambda: [b for b in dialog.findChildren(QPushButton) if b.text().startswith("Use ")]
                self.assertTrue(self.pump(lambda: len(picks()) == len(drives)))
                found.extend(b.text() for b in dialog.findChildren(QPushButton) if b.property("kind") == "primary")
                return 0

            with mock.patch.object(self.model, "drive_choices", return_value=drives), \
                    mock.patch.object(Dialog, "exec", run):
                self.assertIsNone(self.model.pick_folder(None, "Title", "Detail", MIN_FREE))
            return found

        a, b, c = (Path(f"{name}:/Sharever Connect Servers") for name in "CDE")
        self.assertEqual(red([(a, 90 * GIB, True), (b, 400 * GIB, True), (c, 400 * GIB, True)]),
                         [f"Use D: · {state.size_text(400 * GIB)} free"])
        self.assertEqual(red([(a, 5 * GIB, False)]), ["Choose folder…"], "no drive has room: another folder is the way")

    def test_a_world_with_saves_only_takes_the_folder_they_are_in(self):
        home = self.base / "big"
        question = state.DownloadQuestion(None, self.model, 100 * GIB, saves_in=home)
        self.addCleanup(question.deleteLater)
        self.assertFalse(question.confirm_button.isEnabled())       # the folder is another one already
        self.assertIn(f"saves are in {home}", question.space.text())
        self.change(question, home)
        self.assertTrue(question.confirm_button.isEnabled())
        self.assertIn("That is enough.", question.space.text())
        other = self.base / "small"
        other.mkdir()
        (other / RECEIPT).write_text("{}")                          # not even with server files in it
        self.change(question, other)
        self.assertFalse(question.confirm_button.isEnabled())
        self.assertIn(f"saves are in {home}", question.space.text())

    def test_the_download_question_of_a_web_start_knows_where_the_worlds_saves_are(self):
        from types import SimpleNamespace

        from sharever_connect.command_qt import CommandJobs
        home, asked = self.base / "big", []
        jobs = CommandJobs.__new__(CommandJobs)
        jobs.available = lambda: True
        jobs.journal = mock.Mock()
        jobs.preparation, jobs.warning = self.jobs, lambda text: None
        jobs.hosting = mock.Mock(active=lambda: False)
        jobs.hosting.engine.web_world_folder = lambda world: asked.append(world) or home
        jobs.window = mock.Mock()
        jobs.window.ctx.preparation = self.model
        work = SimpleNamespace(claim=SimpleNamespace(kind="world.prepare", scope=SimpleNamespace(world_id="w")),
                               lease=mock.Mock())
        with mock.patch.object(state, "DownloadQuestion") as question:
            jobs.dispatch(work)
        self.assertEqual((asked, question.call_args.kwargs["saves_in"]), (["w"], home))

    def test_connects_own_folder_is_never_put_inside_itself(self):
        self.assertEqual(state.servers_folder(self.base / "x"), self.base / "x" / state.SERVERS_FOLDER)
        own = self.base / "x" / state.SERVERS_FOLDER
        self.assertEqual(state.servers_folder(own), own)


if __name__ == "__main__":
    unittest.main()
