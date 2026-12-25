"""0.5.3: the leave dialog says only what is known, and leaves what the player chose (independent review, 24 Dec)."""

import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sharever_connect import save_guard
from sharever_connect.client_mods_qt import SERVER
from sharever_connect.save_guard import FORKED, HERE, NONE, PACKING
from sharever_connect.social import Crew
from sharever_connect.views import friends, save_first, start_guard, world_menu
from sharever_connect.views.common import WORLDS
from tests import test_paused_download
from tests.test_b27_delete_leave import FakeFriends, accepted, wait_for
from tests.test_b27_last_save import Case
from tests.test_b27_leave_real import MAP, ONE, TWO

CREW_A, CREW_B = "c0000000-0000-4000-8000-00000000000a", "c0000000-0000-4000-8000-00000000000b"


def setUpModule():
    folder = tempfile.mkdtemp()
    unittest.addModuleCleanup(shutil.rmtree, folder, True)
    copies = patch.object(save_first, "copies_folder", lambda: Path(folder) / "copies")
    copies.start()
    unittest.addModuleCleanup(copies.stop)


class Truth(Case):
    def guard(self):
        guard = save_first.SaveFirst(SimpleNamespace(crew=self.crew), [(ONE, "Island")], {}, leaving=True)
        self.addCleanup(guard.deleteLater)
        self.addCleanup(guard.stop)
        guard.look()
        return guard

    def damage(self, package):
        data = bytearray(package.read_bytes())
        data[len(data) // 2] ^= 255
        package.write_bytes(bytes(data))

    def saved_in(self, copy):
        with zipfile.ZipFile(copy) as kept:
            return next(kept.read(name) for name in kept.namelist() if name.endswith(".ark"))

    def test_while_the_saves_are_still_read_nothing_is_claimed(self):
        self.assertFalse(self.sender.recovered)
        guard = self.guard()
        self.assertEqual((guard.warning.text(), guard.state, guard.saves()), (save_guard.READING, "plain", []))
        self.sender.recovered = True
        self.assertEqual(self.where().state, NONE, "this PC never had one")

    def test_a_save_nobody_can_compare_is_only_maybe_the_newest(self):
        self.received()
        self.cloud.list_copy(ONE, "a" * 64, role="source", epoch=4, ownedByYou=False, available=True,
                             at="2026-12-24T10:00:00Z")
        self.ask_again()
        found = self.where()
        self.assertEqual((found.why, found.surely_newest), (save_guard.ONLY_COPY, False))
        self.assertIn("may have the only copy", self.guard().warning.text())
        self.assertNotIn("has the newest save", save_guard.ONLY_COPY)

    def test_a_newer_save_another_pc_sent_is_never_called_ours(self):
        self.packed_world()
        ours = self.sender.latest[ONE]["sha256"]
        arrived = self.root / "five.zip"
        arrived.write_bytes(b"package five")
        newer = {"seq": 9, "hostEpoch": 5, "sha256": "5" * 64, "size": arrived.stat().st_size, "title": "x",
                 "savedAt": "2026-12-24T10:00:00Z", "map": "TheIsland", "path": arrived}
        self.crew.store = SimpleNamespace(newest=lambda _world: newer, matching=lambda *_a: None)
        self.cloud.list_copy(ONE, ours, role="source", epoch=4, ownedByYou=True, available=True)   # its own row is late
        self.ask_again()
        found = self.where()
        self.assertEqual((found.state, found.surely_newest), (FORKED, False))

    def test_how_far_behind_is_said_only_of_the_save_it_was_asked_about(self):
        world = self.packed_world()
        ours = self.sender.latest[ONE]["sha256"]
        self.cloud.list_copy(ONE, ours, role="source", epoch=4, at="2026-12-23T10:40:00Z", ownedByYou=True, available=True)
        self.cloud.list_copy(ONE, "b" * 64, epoch=4, at="2026-12-23T10:00:00Z", ownedByYou=False, available=True)
        guard = self.guard()
        self.assertIn("40 minutes older", guard.warning.text())
        self.save(world, MAP + b"five hours later")
        guard.ask()
        self.assertEqual(guard.where[ONE].state, PACKING)
        self.assertNotIn("older", guard.warning.text(), "that was the save before")
        self.tick(4, leaves=False)
        guard.ask()
        self.assertEqual(guard.where[ONE].state, HERE)
        self.assertNotIn("40 minutes", guard.warning.text())
        self.assertIn("older", guard.warning.text(), "asked anew once it is packed")

    def test_why_no_copy_was_kept_stays_while_the_save_is_packed(self):
        world = self.packed_world()
        self.save(world, MAP + b"new")
        guard = self.guard()
        self.assertEqual(guard.state, "packing")
        blocked = self.root / "blocked"
        blocked.write_bytes(b"x")   # a file where the folder should be
        guard.keep(blocked)
        self.assertTrue(wait_for(lambda: guard.state != "copying"))
        guard.poll()
        self.assertEqual(guard.state, "packing")
        self.assertTrue(guard.status.text().startswith("No copy was kept"), guard.status.text())

    def test_a_package_that_is_gone_leaves_the_saves_own_files_to_copy(self):
        self.packed_world(data=MAP + b"MINE")
        for over in (False, True):   # ready to send, and another PC hosts the world now
            with self.subTest(over=over):
                if over:
                    self.retired.add((ONE, 4))
                known = self.where()
                kept, self.sender.paths[ONE] = self.sender.paths[ONE], self.root / "gone.zip"
                if kept.exists():
                    kept.rename(self.root / f"away-{over}")
                try:
                    copy = save_guard.keep_copy(self.crew, ONE, f"Island {over}", self.root, known)
                    self.assertTrue(self.saved_in(copy).endswith(b"MINE"))
                finally:
                    (self.root / f"away-{over}").rename(kept)
                    self.sender.paths[ONE] = kept

    def test_an_older_save_never_stands_in_for_a_damaged_package(self):
        world = self.packed_world(data=MAP + b"OLD")
        new = self.save(world, MAP + b"NEW")
        self.sender.want(ONE)
        self.tick(4)
        shutil.rmtree(new.path)
        (world.directory / "TheIsland.ark").unlink()
        self.assertFalse(self.where().files)
        self.damage(self.sender.paths[ONE])
        with self.assertRaises(save_guard.CopyFailed):
            save_guard.keep_copy(self.crew, ONE, "Island", self.root)

    def test_a_world_that_stopped_meanwhile_isnt_called_running(self):
        world = self.packed_world()
        self.engine.run = SimpleNamespace(world=world.key)
        ctx = SimpleNamespace(crew=self.crew, toast=lambda *_a: None, leaving=self.leaving)
        dialog = world_menu.LeaveDialog(None, "Island", "Bence", ctx, ONE, guarded=True, running=True, where={})
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.guard.stop)
        dialog.guard.look()
        self.assertEqual(dialog.confirm_button.text(), save_first.GO_THERE)
        self.engine.run = None
        self.tick(2, leaves=False)
        dialog.guard.ask()
        self.assertIn(dialog.confirm_button.text(), (save_first.KEEP_LEAVE, save_first.SEND_LEAVE))
        self.assertTrue(dialog.stop_first.isHidden())
        self.assertFalse(dialog.without_button.isHidden())

    def test_a_reason_can_stand_alone(self):
        self.assertEqual(save_guard.ONLY_HERE, "Nobody else has the newest save from this PC now.")

    def test_leave_without_a_copy_leaves_an_old_waiting_leave_whatever_is_here(self):
        world = self.packed_world()
        self.save(world, b"x", held=True)
        self.ask_leave()
        self.tick()

        def drive(dialog):
            dialog.guard.look()
            dialog.without_button.click()
            self.save(world, b"yy", held=True)   # a newer one, right after the click

        self.run_leave(drive)
        self.at += 100
        self.tick()
        self.assertEqual([path for path, _body in self.site.calls if path == "worlds/leave"], ["worlds/leave"])
        self.assertEqual(self.leaving.entries, {})

    def test_that_choice_is_kept_on_disk_and_waits_only_for_a_running_world(self):
        world = self.packed_world()
        self.save(world, b"x", held=True)
        self.ask_leave()
        self.engine.run = SimpleNamespace(world=world.key)
        key = next(iter(self.leaving.entries))
        self.assertTrue(self.leaving.leave_without(key, None))
        self.assertIn(key, self.leaving.entries, "never while it runs here")
        self.assertIs(self.leaving._clean(dict(self.leaving.entries[key]))["without"], True)
        self.assertNotIn("without", self.leaving._clean({**self.leaving.entries[key], "without": "yes"}))


class WhichCrew(unittest.TestCase):
    def crew_of(self, world, crews, whole=True):
        return world_menu.crew_of(SimpleNamespace(social=SimpleNamespace(crews=crews, crews_whole=whole)), ("web", world))

    def test_a_crew_of_the_same_name_is_never_taken_for_it(self):
        other = Crew(CREW_B, "Friday crew", "member")
        world = {"worldId": ONE, "crewId": CREW_A, "crewName": "Friday crew"}
        self.assertIsNone(self.crew_of(world, (other,)))
        self.assertIsNone(self.crew_of({**world, "crewId": None}, (other,), whole=False), "one couldn't be read")
        self.assertIs(self.crew_of({**world, "crewId": None}, (other,)), other)
        self.assertIs(self.crew_of(world, (other, mine := Crew(CREW_A, "Friday crew", "member"))), mine)


class YourOwnWorlds(Case):
    def test_your_own_world_stays_in_your_list(self):
        listed = [{"worldId": ONE, "role": "owner"}, {"worldId": TWO, "role": "player"}]
        views = {WORLDS: SimpleNamespace(web=SimpleNamespace(worlds=listed))}
        ctx = SimpleNamespace(crew=self.crew, leaving=self.leaving, toast=lambda *_a: None,
                              window=SimpleNamespace(views=views))
        self.assertEqual(friends.own_worlds(ctx), {ONE})
        self.assertEqual(friends.own_worlds(SimpleNamespace()), set())
        said = []

        def exec_(dialog):
            said.append(dialog.detail.text())
            return save_first.Dialog.DialogCode.Rejected

        with patch.object(save_first.LeaveCrewDialog, "exec", exec_):
            for worlds in ((ONE, TWO), (TWO,), (ONE,)):
                crew = Crew(CREW_A, "Friday crew", "member", (), tuple((w, {ONE: "Mine", TWO: "Theirs"}[w]) for w in worlds))
                FakeFriends(ctx).ask_leave(crew, list(crew.worlds), {})
        self.assertEqual(said, [
            "Theirs goes from your list. Your own world stays in it. You can join again with an invite code.",
            "Theirs goes from your list. You can join again with an invite code.",
            "Your own world stays in your list. You can join again with an invite code."])


class OneYesOneStart(test_paused_download.Case):
    def test_a_yes_holds_for_that_world_only(self):
        """0.5.4: the yes pauses the download, so nothing is asked until one runs again; then every start asks."""
        model = self.make()
        ctx, asked = SimpleNamespace(client_mods=model), []

        def ask(*words, **_more):
            asked.append(words[2])
            return True

        for count, (world_id, name) in enumerate(((test_paused_download.OTHER, "The Island"), (None, "Fjord"),
                                                  (None, "Aberration")), 1):
            self.settle(lambda: model.job is None and not model.fresh_downloads)
            model.download(test_paused_download.WORLD, SERVER)
            self.settle(lambda: model.job is not None)
            self.assertTrue(start_guard.allow_start(ctx, None, world_id, name, ask))
            self.assertTrue(start_guard.allow_start(ctx, None, world_id, name, ask), "it is paused: nothing to ask")
            self.assertEqual(len(asked), count, "once for each world, not once for the download")
        self.settle(lambda: model.job is None)


if __name__ == "__main__":
    unittest.main()
