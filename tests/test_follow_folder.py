"""A server folder moved by hand (26 Dec, a friend's PC: C: to D:, chosen again in Settings).

The record of each world names its server folder. A Connect before 0.5.6 only switched folders, and Explorer moves
anything: the record then named a folder that was gone, the Saves tab was empty, Recently deleted too, and a start
asked another PC for a save this PC had. ArkHosting.follow_folder and deleted_worlds go by where the world's own
folder is, and only when that is certain.
"""

import os
import shutil
import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.replication import kept_saves

KEPT, REMOVED = "313dd61d-1683-4022-a691-4919f2d121f2", "413dd61d-1683-4022-a691-4919f2d121f3"


class Protection:
    def protect(self, data):
        return data[::-1]

    def unprotect(self, data):
        return data[::-1]


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class FollowFolderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for target, answer in (("uses_executable", False), ("server_build", "1")):
            patcher = patch(f"sharever_connect.ark_hosting.{target}", lambda _, answer=answer: answer)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.root = Path(folder.name)
        self.old, self.new, self.state = self.root / "c" / "Servers", self.root / "d" / "Servers", self.root / "state"
        (self.old / "server").mkdir(parents=True)
        (self.root / "d").mkdir()
        self.state.mkdir()
        self.engine = ArkHosting(self.state / "worlds.json", lambda evidence: None, protection=Protection())
        for world_id, title in ((KEPT, "Kept"), (REMOVED, "Removed")):
            world = World(uuid.UUID(world_id).hex, "Ragnarok", title, str(self.old), has_verified_save=True, studio=True,
                          managed_epoch=2, session_name=title)
            own_world_directory(world, allow_create=True)
            (world.directory / "Ragnarok.ark").write_bytes(b"map-1" * 1000)
            self.engine.worlds[world.key] = world
            world_saves.take(world, "pre-stop")
        self.engine._write(run=None)
        self.engine.delete_world(uuid.UUID(REMOVED).hex)   # Remove from this PC: it waits under Recently deleted

    def reopened(self):
        engine = ArkHosting(self.state / "worlds.json", lambda evidence: None, protection=Protection())
        engine.restore()
        return engine

    def kept(self, engine):
        return engine.worlds[uuid.UUID(KEPT).hex]

    def test_a_folder_moved_by_hand_is_followed(self):
        shutil.move(str(self.old), str(self.new))
        engine = self.reopened()
        self.assertEqual(world_saves.snapshots(self.kept(engine)), [], "0.5.7: the Saves tab was empty")
        self.assertTrue(engine.follow_folder(self.new))
        world = self.kept(engine)
        self.assertEqual(Path(world.install), self.new)
        self.assertTrue(world.has_verified_save)
        self.assertEqual(len(world_saves.snapshots(world)), 1)
        self.assertTrue(engine.keeps_save_of(KEPT, [str(self.new)]))
        self.assertEqual(Path(self.kept(self.reopened()).install), self.new, "written, not only remembered")
        self.assertFalse(engine.follow_folder(self.new), "nothing to do the second time")

    def stays(self, engine):
        self.assertFalse(engine.follow_folder(self.new))
        self.assertEqual(Path(self.kept(engine).install), self.old)
        self.assertEqual(Path(self.kept(self.reopened()).install), self.old)

    def test_a_copy_is_not_followed(self):
        shutil.copytree(self.old, self.new)   # the old folder still has the world: it stays the world
        self.stays(self.reopened())

    def test_not_while_its_drive_is_away(self):
        shutil.copytree(self.old, self.new)
        shutil.move(str(self.old), str(self.root / "aside"))
        with patch.object(ArkHosting, "_drive_here", staticmethod(lambda world: False)):
            self.stays(self.reopened())

    def test_not_into_another_worlds_folder(self):
        shutil.move(str(self.old), str(self.new))
        marker = self.new / self.kept(self.engine).directory.relative_to(self.old) / "sharever-world.json"
        marker.write_text('{"version": 1, "id": "%s", "map": "Ragnarok"}' % uuid.UUID(REMOVED).hex, encoding="utf-8")
        self.stays(self.reopened())

    def test_not_while_a_world_runs(self):
        shutil.move(str(self.old), str(self.new))
        engine = self.reopened()
        engine.run = object()
        self.assertFalse(engine.follow_folder(self.new))
        self.assertEqual(Path(self.kept(engine).install), self.old)

    def test_recently_deleted_comes_along(self):
        shutil.move(str(self.old), str(self.new))
        engine = self.reopened()
        engine.follow_folder(self.new)
        roots = [str(self.new), str(self.old)]
        listed = engine.deleted_worlds(roots)
        self.assertEqual([(world.title, Path(world.install)) for world, _, _ in listed], [("Removed", self.new)])
        self.assertTrue(engine.keeps_save_of(REMOVED, roots), "a start goes on from the kept save, never empty")
        engine.restore_deleted(str(self.new), uuid.UUID(REMOVED).hex)
        back = engine.worlds[uuid.UUID(REMOVED).hex]
        self.assertTrue(back.has_verified_save)
        self.assertEqual((back.directory / "Ragnarok.ark").read_bytes(), b"map-1" * 1000)
        self.assertEqual(engine.deleted_worlds(roots), [])

    def test_a_copied_folder_lists_a_deleted_world_once(self):
        shutil.copytree(self.old, self.new)
        listed = self.reopened().deleted_worlds([str(self.new), str(self.old)])
        self.assertEqual([Path(world.install) for world, _, _ in listed], [self.old])

    def test_a_save_that_arrives_goes_into_the_moved_folder(self):
        """Start here after a move by hand: the save comes in over the world as it is, with its earlier saves kept."""
        world = self.kept(self.engine)
        out = self.root / "out"
        out.mkdir()
        package = self.engine.export_handover(world.key, out, world_id=KEPT, host_epoch=2)
        shutil.move(str(self.old), str(self.new))
        engine = self.reopened()
        engine.import_handover(self.new, package, latest=True)
        world = self.kept(engine)
        self.assertEqual(Path(world.install), self.new)
        self.assertTrue(world_saves.snapshots(world), "the saves from before the move are still listed")
        self.assertTrue(world.has_verified_save)
        self.assertEqual((world.directory / "Ragnarok.ark").read_bytes(), b"map-1" * 1000)


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class OldCopyTests(FollowFolderTests):
    """A copy of the server folder is not the world: someone copies it to D:, plays on for a week on C:, deletes C: and
    chooses D:. Going on from D: would lose the week without a word, while this PC keeps the last save it packed."""

    def setUp(self):
        super().setUp()
        self.handover = self.state / "handover"
        self.engine.kept_saves = lambda world_id: kept_saves(self.handover, world_id)

    def reopened(self):
        engine = super().reopened()
        engine.kept_saves = lambda world_id: kept_saves(self.handover, world_id)
        return engine

    def play_on(self, content=b"map-2"):
        """A week on C:, and the save this PC packs at the stop (state/handover/replicas-out)."""
        world = self.kept(self.engine)
        (world.directory / "Ragnarok.ark").write_bytes(content * 1000)
        out = self.handover / "replicas-out" / KEPT
        out.mkdir(parents=True, exist_ok=True)
        return self.engine.export_handover(world.key, out, world_id=KEPT, host_epoch=2)

    def test_an_old_copy_is_not_taken_for_the_world(self):
        shutil.copytree(self.old, self.new)
        package = self.play_on()
        shutil.rmtree(self.old)
        engine = self.reopened()
        self.assertEqual(kept_saves(self.handover, KEPT), [(True, 2, package.seq)])
        self.assertFalse(engine.follow_folder(self.new))
        # "Get this PC ready" lists the world in today's server folder: not by this way either (drill on Windows).
        self.assertFalse(engine.note_web_world(self.new, Scope(KEPT, 3, 1), "Ragnarok", "Kept"))
        self.assertEqual(Path(self.kept(engine).install), self.old)
        self.assertFalse(engine.keeps_save_of(KEPT, [str(self.new)]), "the start brings the newest save in first")
        engine.import_handover(self.new, package, latest=True)
        world = self.kept(engine)
        self.assertEqual(Path(world.install), self.new)
        self.assertEqual((world.directory / "Ragnarok.ark").read_bytes(), b"map-2" * 1000, "the week is not lost")
        self.assertGreaterEqual(len(world_saves.snapshots(world)), 2, "and the old copy’s saves are still listed")

    def test_an_old_copy_is_not_listed_as_a_new_world_when_the_records_are_new(self):
        shutil.copytree(self.old, self.new)
        self.play_on()
        shutil.rmtree(self.old)
        (self.state / "worlds.json").unlink()
        engine = self.reopened()
        self.assertFalse(engine.note_web_world(self.new, Scope(KEPT, 3, 1), "Ragnarok", "Kept"))
        self.assertEqual(engine.worlds, {})
        self.assertFalse(engine.keeps_save_of(KEPT, [str(self.new)]))

    def test_without_a_file_there_the_world_moves_to_todays_server_folder(self):
        self.play_on()
        shutil.rmtree(self.old)
        (self.new / "server").mkdir(parents=True)
        engine = self.reopened()
        self.assertTrue(engine.note_web_world(self.new, Scope(KEPT, 3, 1), "Ragnarok", "Kept"))
        self.assertEqual(Path(self.kept(engine).install), self.new)
        self.assertFalse(engine.keeps_save_of(KEPT, [str(self.new)]), "never an empty start: its save comes in first")

    def test_the_moved_folder_itself_is_followed_with_a_packed_save(self):
        self.play_on()
        shutil.move(str(self.old), str(self.new))
        engine = self.reopened()
        self.assertTrue(engine.follow_folder(self.new))
        self.assertEqual((self.kept(engine).directory / "Ragnarok.ark").read_bytes(), b"map-2" * 1000)

    def test_a_copy_from_the_crew(self):
        shutil.move(str(self.old), str(self.new))
        for case, kept, followed in (
                ("another PC played last (a later host epoch): the start brings it in", [(False, 3, 9)], True),
                ("this PC hosted after it and its folder never had it: an old copy", [(False, 1, 9)], False),
                ("the kept saves can’t be read: never on a guess", OSError("in use"), False)):
            with self.subTest(case):
                engine = self.reopened()

                def answer(world_id, kept=kept):
                    if isinstance(kept, Exception):
                        raise kept
                    return kept
                engine.kept_saves = answer
                self.assertEqual(engine.follow_folder(self.new), followed)
                if followed:   # back, for the next case
                    engine.worlds[uuid.UUID(KEPT).hex] = replace(self.kept(engine), install=str(self.old))
                    engine._write(run=None)

    def test_a_copy_this_folder_took_in_is_no_reason(self):
        shutil.move(str(self.old), str(self.new))
        there = replace(self.kept(self.engine), install=str(self.new))
        world_handoff.log_adopt(there, SimpleNamespace(seq=9, host_epoch=1, sha256="ab" * 32))
        engine = self.reopened()
        engine.kept_saves = lambda world_id: [(False, 1, 9)]
        self.assertTrue(engine.follow_folder(self.new))

    def test_an_own_save_from_before_a_later_takeover_is_no_reason(self):
        """This PC packed number 50 long ago; the world then came back from another PC into a new folder."""
        shutil.move(str(self.old), str(self.new))
        there = replace(self.kept(self.engine), install=str(self.new))
        world_handoff.log_adopt(there, SimpleNamespace(seq=3, host_epoch=5, sha256="ab" * 32))
        engine = self.reopened()
        engine.kept_saves = lambda world_id: [(True, 2, 50)]
        self.assertTrue(engine.follow_folder(self.new))

    def test_a_deleted_world_in_an_old_copy_is_not_offered(self):
        """Removed, copied, brought back, played on, removed again, the old folder deleted: the copy's backup is old."""
        shutil.copytree(self.old, self.new)
        shutil.rmtree(self.old)
        engine = self.reopened()
        self.assertEqual([world.title for world, _, _ in engine.deleted_worlds([str(self.new)])], ["Removed"])
        engine.kept_saves = lambda world_id: [(True, 2, 99)] if world_id == REMOVED else []
        self.assertEqual(engine.deleted_worlds([str(self.new)]), [])
        self.assertFalse(engine.keeps_save_of(REMOVED, [str(self.new)]))

    def test_after_the_update_a_newer_save_from_the_crew_is_the_one_the_start_takes(self):
        """The friend's PC, first start of 0.5.8: its folder was moved by hand and has saves, and another PC played the
        world since. The folder is followed, and Start here still goes on from the crew's newer save; what this PC had
        stays as a save to go back to."""
        other_root, other_state = self.root / "other" / "Servers", self.root / "other-state"
        (other_root / "server").mkdir(parents=True)
        other_state.mkdir()
        other = ArkHosting(other_state / "worlds.json", lambda evidence: None, protection=Protection())
        theirs = replace(self.kept(self.engine), install=str(other_root), managed_epoch=3)
        own_world_directory(theirs, allow_create=True)
        (theirs.directory / "Ragnarok.ark").write_bytes(b"map-9" * 1000)
        other.worlds[theirs.key] = theirs
        other._write(run=None)
        out = self.root / "sent"
        out.mkdir()
        package = other.export_handover(theirs.key, out, world_id=KEPT, host_epoch=3)

        shutil.move(str(self.old), str(self.new))
        engine = self.reopened()
        engine.kept_saves = lambda world_id: [(False, 3, package.seq)]   # it arrived as a crew copy
        self.assertTrue(engine.follow_folder(self.new), "another PC played last: no reason to leave the folder unknown")
        before = len(world_saves.snapshots(self.kept(engine)))
        engine.import_handover(self.new, package, latest=True)         # Start here: sharever.app names it the newest
        world = self.kept(engine)
        self.assertEqual((world.directory / "Ragnarok.ark").read_bytes(), b"map-9" * 1000, "the crew's newer save")
        self.assertIsNone(world.managed_epoch, "its start here sets the new host epoch")
        kept = world_saves.snapshots(world)
        self.assertGreater(len(kept), before)
        self.assertEqual(sorted(item.reason for item in kept), ["handoff", "pre-stop"],
                         "what this PC had (its save from the last stop) can be gone back to")


if __name__ == "__main__":
    unittest.main()
