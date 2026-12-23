"""0.5.0: leaving a world or a crew never takes its newest save away from the others. The real engine, replication
code and handover log on temporary folders (tests.test_handover's setup); sharever.app is a fake."""
import os
import shutil
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sharever_connect import leave_guard, world_saves
from sharever_connect.ark_hosting import Phase
from sharever_connect.handover_log import HandoverLog
from sharever_connect.leave_guard import FREE, MAYBE, RUNNING, SEND
from sharever_connect.social import Crew, SocialError
from tests import test_friends, test_handover   # as modules: their own tests don't run twice
from tests.test_handover import KEY, WORLD_ID, write_saves
from tests.test_world_menu import FRIENDS, FakePage

OTHER = "7d3f1f0e-55a5-4c1c-9e5e-0d1f2a3b4c5d"
STOPPED = SimpleNamespace(process_running=False, phase=Phase.STOPPED)


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class StatusTests(unittest.TestCase):
    snapshot = test_handover.ReplicationTests.snapshot

    def setUp(self):
        test_handover.ReplicationTests.setUp(self)
        self.sender.log = HandoverLog(self.root / "log.json")
        self.crew = SimpleNamespace(engine=self.engine, sender=self.sender, log=self.sender.log,
                                    install=lambda: self.root / "hosting", spawn=lambda work, done: done(work(), None))

    def status(self, world_id=WORLD_ID):
        return leave_guard.status(self.crew, world_id)

    def stop(self, pack=True):
        self.snapshot(b"one", "automatic")
        self.sender.tick(self.evidence)
        self.engine.run = None
        self.snapshot(b"last", "pre-stop")
        if pack:
            self.sender.tick(STOPPED)

    def confirm(self):
        self.sender.log.note(WORLD_ID, "confirmed", "", side="host", sha256=self.sender.latest[WORLD_ID]["sha256"])

    def test_a_world_that_never_ran_here_is_free_to_leave(self):
        self.assertEqual(self.status(OTHER), FREE)
        self.crew.install = lambda: None   # this PC never hosted anything
        self.assertEqual(self.status(OTHER), FREE)

    def test_from_running_to_a_crew_pc_having_it(self):
        self.assertEqual(self.status(), RUNNING)
        self.stop(pack=False)
        self.assertEqual(self.status(), MAYBE, "saved, not packed yet")
        self.sender.tick(STOPPED)
        self.assertEqual(self.status(), SEND)
        self.confirm()
        self.assertEqual(self.status(), FREE)

    def test_a_newer_save_after_the_confirmed_one(self):
        self.stop()
        self.confirm()
        write_saves(self.world, b"played on")   # the server closed by itself: only ARK's own files have it
        self.assertEqual(self.status(), MAYBE)
        world_saves.take(self.world, "manual")   # kept, not packed
        self.assertEqual(self.status(), MAYBE)

    def test_another_confirmed_save_is_not_this_one(self):
        self.stop()
        self.sender.log.note(WORLD_ID, "confirmed", "", side="host", sha256="0" * 64)
        self.assertEqual(self.status(), SEND)

    def test_what_cant_be_read_counts_as_the_newest_save(self):
        self.stop()
        package = self.sender.paths[WORLD_ID]
        for name, spoil in (("the package is gone", package.unlink),
                            ("no package was read back", self.sender.latest.clear)):
            with self.subTest(name):
                spoil()
                self.assertEqual(self.status(), MAYBE)
        with patch.object(world_saves, "snapshots", side_effect=OSError("drive gone")):
            self.assertEqual(self.status(), MAYBE)
        self.crew.sender = None
        self.assertEqual(self.status(), MAYBE)
        self.assertEqual(leave_guard.status(None, WORLD_ID), MAYBE)

    def test_a_damaged_newest_copy_and_a_held_one(self):
        self.stop()
        self.confirm()
        newest = self.snapshot(b"newer", "manual")
        (newest.path / world_saves.MANIFEST).write_text("{", encoding="utf-8")
        self.assertEqual(self.status(), MAYBE, "a newer copy that can't be read is never skipped")
        shutil.rmtree(newest.path)
        write_saves(self.world, b"last")
        self.assertEqual(self.status(), FREE)
        world_saves.set_held(self.world, 2, True)
        self.assertEqual(self.status(), MAYBE)

    def test_the_drive_with_the_saves_is_gone(self):
        self.stop()
        self.confirm()
        shutil.rmtree(self.root / "hosting" / "worlds")
        shutil.rmtree(self.world.directory)
        self.assertEqual(self.status(), MAYBE)

    def test_packed_here_once_and_nothing_left_of_it(self):
        self.stop()
        self.engine.worlds.clear()
        shutil.rmtree(self.root / "hosting" / "worlds")
        shutil.rmtree(self.root / "out")
        self.sender.latest.clear()
        self.sender.packed.clear()
        self.assertEqual(self.status(), MAYBE)

    def test_another_pc_hosts_it_now_or_it_was_deleted_for_everyone(self):
        self.stop()
        self.engine.mark_superseded({WORLD_ID: 1})
        self.assertEqual(self.status(), SEND)
        self.engine.mark_superseded({WORLD_ID: 2})
        self.assertEqual(self.status(), FREE)

    def test_a_save_another_pc_sent_is_free_until_it_is_played_here(self):
        self.engine.run = None
        self.engine.worlds[KEY] = self.world = replace(self.world, managed_epoch=None)
        self.snapshot(b"theirs", "handoff")
        self.assertEqual(self.status(), FREE)
        self.snapshot(b"theirs", "pre-delete")   # deleted from this PC: the same save, kept once more
        self.assertEqual(self.status(), FREE)
        self.engine.worlds[KEY] = self.world = replace(self.world, managed_epoch=3)
        self.snapshot(b"mine", "pre-stop")
        self.assertEqual(self.status(), MAYBE)

    def test_deleted_from_this_pc_keeps_the_answer(self):
        self.stop()
        (self.root / "state").mkdir(exist_ok=True)
        self.engine.delete_world(KEY)
        self.assertEqual(self.status(), SEND, "the package is still here to send")
        self.confirm()
        self.assertEqual(self.status(), FREE)
        (self.root / "hosting" / "worlds" / KEY / "deleted.json").unlink()
        self.assertEqual(self.status(), MAYBE, "saves of a world Connect doesn't know")

    def test_it_never_changes_a_file(self):
        self.stop()
        files = lambda: {str(p): (p.stat().st_mtime_ns, p.read_bytes()) for p in self.root.rglob("*") if p.is_file()}   # noqa: E731
        before = files()
        self.status()
        self.assertEqual(files(), before)

    # The two ways to leave -----------------------------------------------------------------------------
    def leave_world(self):
        from sharever_connect.components import Dialog
        from sharever_connect.views import world_menu
        page, said = FakePage(("web", dict(FRIENDS, worldId=WORLD_ID))), []
        page.ctx.crew = self.crew
        with patch.object(world_menu.LeaveDialog, "exec", lambda d: Dialog.DialogCode.Accepted), \
                patch.object(world_menu, "dialog", lambda _parent, title, why: said.append((title, why))):
            world_menu.WorldMenu(page).run("leave")
        return page.ctx.social.calls, said

    def test_leave_world_stops_with_a_message(self):
        self.stop()
        calls, said = self.leave_world()
        self.assertEqual(calls, [])
        self.assertEqual(said, [("You’re still in Bence's Island", leave_guard.HOW_SHARED)])
        self.confirm()
        calls, said = self.leave_world()
        self.assertEqual((calls, said), ([("worlds/leave", {"worldId": WORLD_ID})], []))
        self.crew = None
        self.assertEqual(self.leave_world()[0], [], "nothing known: it stays")


class CrewTests(test_friends.Case):
    """Leave crew asks for every world the crew has at that moment."""

    def leave(self, states, worlds=((WORLD_ID, "Island"),), known=((WORLD_ID, "Island"),)):
        from sharever_connect.views import friends as page
        feed = self.make_feed()
        self.fake.crew_list = (Crew(test_friends.CREW, "Friday crew", "member", (), tuple(worlds)),)
        said, errors = [], []
        view = SimpleNamespace(ctx=SimpleNamespace(crew=object()), feed=feed, confirm=lambda *a: True,
                               window=lambda: None, report=lambda error, code=None: errors.append((error, code)))
        view.stay = lambda crew, found: page.FriendsView.stay(view, crew, found)
        with patch.object(leave_guard, "status", lambda _crew, world_id: states.get(world_id, FREE)), \
                patch.object(page, "dialog", lambda _parent, title, why: said.append((title, why))):
            page.FriendsView.leave(view, Crew(test_friends.CREW, "Friday crew", "member", (), tuple(known)))
            self.settle()
            self.settle()
        left = [call for call in self.fake.calls if call[:2] == ("parity", "crews/leave")]
        return left, said, errors

    def test_a_crew_with_its_saves_elsewhere_is_left(self):
        left, said, errors = self.leave({})
        self.assertEqual((len(left), said, errors), (1, [], [(None, None)]))

    def test_the_newest_save_here_keeps_this_pc_in_the_crew(self):
        for state in (SEND, MAYBE, RUNNING):
            with self.subTest(state):
                left, said, errors = self.leave({WORLD_ID: state})
                self.assertEqual((left, errors), ([], []))
                self.assertEqual(said, [("You’re still in Friday crew", "Island: " + leave_guard.HOW[state])])

    def test_a_world_the_page_doesnt_know_of_yet_counts_too(self):
        left, said, _errors = self.leave({OTHER: SEND}, worlds=((WORLD_ID, "Island"), (OTHER, "New one")))
        self.assertEqual(left, [])
        self.assertIn("New one: ", said[0][1])

    def test_without_the_crews_worlds_nothing_is_left(self):
        client = self.make_feed() and self.fake
        client.fail["crews"] = SocialError("network")
        with patch.object(self, "make_feed", lambda: self.feed):
            left, _said, errors = self.leave({})
        self.assertEqual(left, [])
        self.assertEqual(errors[0][1], "network")

    def test_the_words_keep_to_the_rules(self):
        for words in (*leave_guard.HOW.values(), leave_guard.HOW_SHARED):
            self.assertNotRegex(words, r"\b([Ww]e|us|our)\b")
            self.assertLessEqual(len(words), 260)


if __name__ == "__main__":
    unittest.main()
