"""Which mods a save was made with (22 Dec): a small, atomic mods.json beside each save copy and backup, the
"12 mods" chip in the backups list, and the difference told before a restore (which never changes mods)."""

import hashlib
import json
import os
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from sharever_connect import save_mods, world_saves
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.save_storage import prune_backup_zips
from sharever_connect.world_backup import backup_world

WORLD = "0f6d6c2e-6d5f-4b8e-9a51-6f0f7d1d2c3b"
TITLES = {"731604991": "Structures Plus", "1404697612": "Awesome SpyGlass!"}


def titles(_install, number):
    return TITLES.get(number)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.install = self.root / "install"
        self.world = World(uuid.UUID(WORLD).hex, "TheIsland", "Crew Island", str(self.install), studio=True,
                           managed_epoch=1)
        own_world_directory(self.world, allow_create=True)
        (self.world.directory / "TheIsland.ark").write_bytes(b"map")
        (self.world.directory / "1.arkprofile").write_bytes(b"player")
        patcher = patch("sharever_connect.ark_studio.mod_name", side_effect=titles)
        patcher.start()
        self.addCleanup(patcher.stop)
        # A Workshop name Connect knows wins over the folder's: none that another test left here.
        known = patch.dict("sharever_connect.workshop_search._titles", clear=True)
        known.start()
        self.addCleanup(known.stop)

    def prepared(self, mods, desired=None, map_id="TheIsland"):
        """What the host really prepared (and applied): studio/prepared-<id>.json and studio/applied.json."""
        state = self.install / "studio"
        state.mkdir(parents=True, exist_ok=True)
        plan = {"scope": [WORLD, 3, 1], "map": map_id, "branch": "public", "build": "1",
                "depot": "2", "order": [number for number, _ in mods]}
        (state / f"prepared-{WORLD}.json").write_text(json.dumps(
            {"version": 1, "plan": plan, "checkedAt": 1,
             "mods": [{"id": number, "version": version, "sha": "0" * 64, "job": "j"} for number, version in mods]}))
        if desired is not None:
            (state / "applied.json").write_text(json.dumps({"version": 1, "plan": plan, "desired": desired}))


class SidecarTests(Base):
    def test_a_save_copy_notes_the_mods_the_host_ran_in_load_order_with_the_map(self):
        self.prepared([("731604991", "5309"), ("1404697612", "77")], desired=["731604991", "999", "1404697612"])
        snapshot, _ = world_saves.take(self.world, "manual")
        sidecar = snapshot.path / save_mods.NAME
        data = json.loads(sidecar.read_text())
        self.assertEqual(data, {"version": 1, "map": "TheIsland", "mods": [
            {"id": "731604991", "title": "Structures Plus", "workshopVersion": "5309", "enabled": True},
            {"id": "999", "enabled": False},
            {"id": "1404697612", "title": "Awesome SpyGlass!", "workshopVersion": "77", "enabled": True}]})
        self.assertEqual([mod.id for mod in snapshot.mods.mods], ["731604991", "999", "1404697612"])
        self.assertEqual(save_mods.chip_text(snapshot.mods), "2 mods")
        # Small, and no personal paths.
        text = sidecar.read_text()
        self.assertLess(len(text), 1024)
        self.assertNotIn(str(self.root), text)
        self.assertNotIn("\\", text)
        self.assertNotIn("/", text)
        # The save files themselves are what they were.
        self.assertEqual((snapshot.path / "TheIsland.ark").read_bytes(), b"map")
        self.assertEqual({name for name, *_ in snapshot.files}, {"TheIsland.ark", "1.arkprofile"})

    def test_a_world_never_prepared_or_a_local_world_gets_no_note(self):
        snapshot, _ = world_saves.take(self.world, "manual")
        self.assertFalse((snapshot.path / save_mods.NAME).exists())
        self.assertIsNone(snapshot.mods)
        local = World("b" * 32, "TheIsland", "Mine", str(self.root / "local"))
        own_world_directory(local, allow_create=True)
        (local.directory / "TheIsland.ark").write_bytes(b"map")
        snapshot, _ = world_saves.take(local, "manual")
        self.assertIsNone(snapshot.mods)
        self.assertEqual(sorted(item.name for item in snapshot.path.iterdir()),
                         ["TheIsland.ark", world_saves.MANIFEST])

    def test_an_old_copy_without_a_note_still_reads_and_restores(self):
        snapshot, _ = world_saves.take(self.world, "manual")
        (self.world.directory / "TheIsland.ark").write_bytes(b"newer map")
        world_saves.restore(self.world, snapshot.seq)
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), b"map")

    def test_a_received_save_notes_the_mods_its_host_sent(self):
        self.prepared([("731604991", "5309")])
        files = [("TheIsland.ark", 3, hashlib.sha256(b"map").hexdigest(), 1)]
        received = world_saves.receive(self.world, 5, files, lambda name: open(self.world.directory / name, "rb"),
                                       mods=save_mods.from_package(self.world, ((731604991, "6000"),)))
        self.assertEqual(received.mods.mods, (save_mods.Mod("731604991", "Structures Plus", "6000", True),))

    def test_a_website_backup_gets_its_note_beside_the_zip_and_loses_it_with_the_zip(self):
        self.prepared([("731604991", "5309")])
        command = str(uuid.uuid4())
        backup_world(self.install, self.world, Scope(WORLD, 3, 1), command, Event(), lambda _: None)
        folder = self.install / "studio/backups" / self.world.key
        archive = folder / (command + ".zip")
        note = save_mods.for_backup(archive)
        self.assertEqual(note.name, command + ".mods.json")
        self.assertEqual(save_mods.read(note).mods, (save_mods.Mod("731604991", "Structures Plus", "5309", True),))
        self.assertEqual(sorted(item.name for item in folder.iterdir()), sorted([archive.name, note.name]))
        prune_backup_zips(folder, keep=0, cap=0)
        self.assertEqual(list(folder.iterdir()), [])


class AtomicTests(Base):
    def test_a_crash_while_writing_leaves_no_half_note_and_the_save_is_still_kept(self):
        self.prepared([("731604991", "5309")])
        def crash(staged, data):   # half the note reaches the disk, then the power goes
            staged.write_bytes(data[:len(data) // 2])
            raise OSError("disk gone")

        with patch("sharever_connect.save_mods._write_staged", side_effect=crash):
            snapshot, created = world_saves.take(self.world, "manual")
        self.assertTrue(created)
        self.assertEqual(sorted(item.name for item in snapshot.path.iterdir()),
                         sorted(["TheIsland.ark", "1.arkprofile", world_saves.MANIFEST]))
        self.assertIsNone(snapshot.mods)

    def test_a_crash_before_the_rename_keeps_the_old_note_whole(self):
        path = self.root / "mods.json"
        first = save_mods.ModSet("TheIsland", (save_mods.Mod("1", "A", "1", True),))
        save_mods.write(path, first)
        with patch("sharever_connect.save_mods.os.replace", side_effect=OSError("power cut")):
            with self.assertRaises(OSError):
                save_mods.write(path, save_mods.ModSet("TheIsland", ()))
        self.assertEqual(save_mods.read(path), first)
        self.assertEqual([item.name for item in self.root.iterdir() if item.is_file()], ["mods.json"])

    def test_a_damaged_note_reads_as_none(self):
        path = self.root / "mods.json"
        path.write_text('{"version": 1, "mods": [{"id": "C:\\\\Users"}]}')
        self.assertIsNone(save_mods.read(path))
        path.write_text("{half")
        self.assertIsNone(save_mods.read(path))


class DifferenceTests(unittest.TestCase):
    def modset(self, *mods):
        return save_mods.ModSet("TheIsland", tuple(save_mods.Mod(number, title, version, True)
                                                   for number, title, version in mods))

    def test_the_lines_name_mods_gone_changed_and_added(self):
        saved = self.modset(("1", "Structures Plus", "10"), ("2", "Dino Storage", "5"), ("3", None, "7"),
                            ("4", "Kibble", "1"))
        now = self.modset(("1", None, "11"), ("4", None, "1"), ("9", None, "2"))
        self.assertEqual(save_mods.difference_lines(saved, now), [
            "This save used 2 mods that aren’t in the world now: Dino Storage, Mod 3",
            "1 mod has a different version now: Structures Plus",
            "1 mod was added since: Mod 9"])

    def test_the_same_mods_or_unknown_say_nothing(self):
        saved = self.modset(("1", "A", "10"))
        self.assertEqual(save_mods.difference_lines(saved, self.modset(("1", None, "10"))), [])
        self.assertEqual(save_mods.difference_lines(saved, None), [])
        self.assertEqual(save_mods.difference_lines(None, saved), [])


class BackupsListTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def rows(self, items):
        from sharever_connect.views.worlds import backup_rows
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        layout = QVBoxLayout(holder)
        buttons = backup_rows(layout, items, "", lambda seq: None)
        return holder, buttons

    def test_the_chip_shows_only_on_copies_with_a_note_and_opens_the_list_in_order(self):
        self.prepared([("731604991", "5309"), ("1404697612", "77")])
        noted, _ = world_saves.take(self.world, "manual")
        (self.install / "studio" / f"prepared-{WORLD}.json").unlink()
        (self.world.directory / "TheIsland.ark").write_bytes(b"map 2")
        plain, _ = world_saves.take(self.world, "manual")
        holder, buttons = self.rows([plain, noted])
        self.assertEqual(len(buttons), 2)
        chips = [item for item in holder.findChildren(QPushButton) if item.property("kind") == "chip"]
        self.assertEqual([chip.text() for chip in chips], ["2 mods"])
        names = [item for item in holder.findChildren(QLabel) if item.text() in TITLES.values()]
        self.assertEqual([item.text() for item in names], ["Structures Plus", "Awesome SpyGlass!"])
        listing = holder.findChild(QWidget, "saveMods")
        self.assertTrue(listing.isHidden())
        chips[0].click()
        self.assertFalse(listing.isHidden())
        chips[0].click()
        self.assertTrue(listing.isHidden())

    def answered(self, asked):
        """Until the restore's question came (its mods are compared off the UI thread first)."""
        import time
        from sharever_connect import frame_clock
        end = time.monotonic() + 5
        while time.monotonic() < end and not asked.called:
            QApplication.processEvents()
            frame_clock.clock().run_waiting()
            time.sleep(0.005)
        self.assertTrue(asked.called, "the question came")

    def ctx(self, items):
        hosting = Mock(busy=False)
        hosting.active.return_value = False
        hosting.snapshots.return_value = items
        hosting.go_back.return_value = True
        return Mock(hosting=hosting)

    def test_before_a_restore_the_difference_is_told_and_restore_is_unchanged(self):
        from sharever_connect.views.worlds import restore_backup
        self.prepared([("731604991", "5309"), ("1404697612", "77")])
        snapshot, _ = world_saves.take(self.world, "manual")
        self.prepared([("731604991", "6000")])   # the world now: SpyGlass gone, Structures Plus updated
        ctx = self.ctx([snapshot])
        started = []
        with patch("sharever_connect.views.worlds.confirm", return_value=True) as asked:
            self.assertTrue(restore_backup(None, ctx, self.world, snapshot.seq, then=lambda: started.append(1)))
            self.answered(asked)
        self.assertEqual(started, [1])
        detail = asked.call_args[0][2]
        self.assertIn("kept as a backup first", detail)
        self.assertIn("This save used 1 mod that isn’t in the world now: Awesome SpyGlass!", detail)
        self.assertIn("1 mod has a different version now: Structures Plus", detail)
        self.assertIn("Going back doesn’t change the world’s mods.", detail)
        ctx.hosting.go_back.assert_called_once_with(self.world.key, snapshot.seq)
        prepared = json.loads((self.install / "studio" / f"prepared-{WORLD}.json").read_text())
        self.assertEqual([item["id"] for item in prepared["mods"]], ["731604991"])

    def test_the_same_mods_or_no_note_add_nothing_to_the_question(self):
        from sharever_connect.views.worlds import restore_backup
        self.prepared([("731604991", "5309")])
        snapshot, _ = world_saves.take(self.world, "manual")
        for items in ([snapshot], [world_saves.Snapshot(snapshot.seq, None, snapshot.created_at, "manual",
                                                         "TheIsland", None, 1, (), snapshot.path)]):
            ctx = self.ctx(items)
            with patch("sharever_connect.views.worlds.confirm", return_value=True) as asked:
                restore_backup(None, ctx, self.world, snapshot.seq)
                self.answered(asked)
            self.assertEqual(asked.call_args[0][2], "The current save is kept as a backup first.")
            ctx.hosting.go_back.assert_called_once_with(self.world.key, snapshot.seq)

    def test_the_backup_is_compared_off_the_ui_thread_and_asked_about_on_it(self):
        import threading
        from sharever_connect.views import worlds
        self.prepared([("731604991", "5309")])
        snapshot, _ = world_saves.take(self.world, "manual")
        ctx = self.ctx([snapshot])
        threads = {}
        real = worlds.mods_difference

        def compared(*args):
            threads["read"] = threading.current_thread() is threading.main_thread()
            return real(*args)

        def confirm(*_args):
            threads["asked"] = threading.current_thread() is threading.main_thread()
            return False
        with patch.object(worlds, "mods_difference", compared), \
                patch.object(worlds, "confirm", side_effect=confirm) as asked:
            worlds.restore_backup(None, ctx, self.world, snapshot.seq)
            self.assertFalse(asked.called, "not asked before the comparison is there")
            self.answered(asked)
        self.assertEqual(threads, {"read": False, "asked": True})
        ctx.hosting.go_back.assert_not_called()


if __name__ == "__main__":
    unittest.main()
