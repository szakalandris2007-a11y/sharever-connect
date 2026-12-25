"""Admins in ARK (its own admin commands), per world: the list each start writes, the hosting panel's steps and
the People tab. Made-up people and files only; no Steam, no network."""

import logging
import os
import shutil
import tempfile
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from sharever_connect.components import Hint
from sharever_connect import admin_sources, hosting_panel, ingame_admins, world_handoff
from sharever_connect.ark_hosting import Evidence, Phase
from sharever_connect.ark_worlds import World
from sharever_connect.hosting_panel import HostingJobs
from sharever_connect.ingame_admins import ME, NO_STEAM, change, rows
from sharever_connect.local import Paths
from sharever_connect.preparation_io import PrepareError
from sharever_connect.social import Person
from sharever_connect.views import world_people
from sharever_connect.views.world_people import WorldPeopleTab
from sharever_connect.world_config import ADMINS, BANS, STUDIO, WorldConfigs, local_owner, restore_access, web_owner
from tests.test_world_people_tab import ADMIN, OWNER, PLAYER, PeopleSocial
from tests.test_world_sets import ALICE, BOB, CAROL, LOCAL, SetsCase, ids
from tests.test_world_settings_tab import WORLD


def texts(widget):
    return [found.text() for found in widget.findChildren(QLabel) if not found.isHidden()]


def tips(widget):
    """What each "?" on it says."""
    return [mark.tip_text for mark in widget.findChildren(Hint) if not mark.isHidden()]


class PerWorldTests(SetsCase):
    """The file ARK reads at each start, through the real commands, engine and save package."""

    def setUp(self):
        super().setUp()
        self.file = "server/ShooterGame/Saved/AllowedCheaterSteamIDs.txt"

    def record(self, pc, world_id):
        return pc.engine.worlds[uuid.UUID(world_id).hex]

    def admins(self, pc):
        path = pc.install / self.file
        return path.read_bytes() if path.exists() else b""

    def test_each_start_writes_that_worlds_admins_only_and_a_right_taken_back_is_gone(self):
        other = self.other()
        self.play(self.a, self.world_id)
        self.play(self.a, other)
        mine, theirs = self.record(self.a, self.world_id), self.record(self.a, other)
        change(mine, ME, True, int(ALICE))
        change(mine, BOB, True, None)
        self.assertEqual(self.admins(self.a), b"", "the other world's files are on disk: nothing changed there")
        self.play(self.a, self.world_id)
        self.assertEqual(self.admins(self.a), ids(ALICE, BOB))
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), b"", "rights never carry over to another world")

        change(theirs, CAROL, True, None)
        change(mine, BOB, False, None)
        self.play(self.a, self.world_id)
        self.assertEqual(self.admins(self.a), ids(ALICE))
        change(mine, ME, False, int(ALICE))
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), ids(CAROL))
        self.play(self.a, self.world_id)
        self.assertEqual(self.admins(self.a), b"")

    def test_the_list_moves_with_the_world_and_a_right_taken_back_there_stays_away(self):
        other = self.other()
        self.play(self.b, other)
        change(self.record(self.b, other), CAROL, True, None)
        self.host(self.a, 1)
        change(self.record(self.a, self.world_id), ALICE, True, None)
        change(self.record(self.a, self.world_id), BOB, True, None)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.assertEqual(self.admins(self.b), ids(ALICE, BOB))
        change(self.record(self.b, self.world_id), BOB, False, None)
        epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertEqual(self.admins(self.a), ids(ALICE))
        self.stopped(self.b)
        self.play(self.b, other)
        self.assertEqual(self.admins(self.b), ids(CAROL))

    def test_the_same_save_brings_its_list_once(self):
        """Nobody played on the other PC, so its save is the one that is here: its list still comes along, and a
        change made here afterwards isn't undone by taking the same save in again."""
        self.host(self.a, 1)
        change(self.record(self.a, self.world_id), BOB, True, None)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        change(self.record(self.b, self.world_id), BOB, False, None)
        self.move(self.b, self.a, epoch)
        world = self.record(self.a, self.world_id)
        self.assertEqual([row.on for row in rows(world, [(BOB, "Rex")], None)], [False, False])
        change(world, CAROL, True, None)
        path = max((self.b.folder / "out").rglob("*.sharever-world"), key=lambda found: found.stat().st_mtime)
        self.a.engine._adopt(world, world_handoff.read_package(path))
        self.assertEqual([row.ref for row in rows(world, (), None) if row.on], [CAROL])

    def test_a_takeover_that_stopped_halfway_still_brings_the_respawn_choice(self):
        """0.5.4 review: the save was in, then the import stopped. The second try finds the same files and only
        adopts them: the one-time respawn a friend's PC did already must not happen here once more."""
        from sharever_connect.wild_wipe_host import NO, PACKAGE_KEY, WAITING
        key = uuid.UUID(self.world_id).hex
        self.host(self.a, 1)
        self.a.engine.respawns.choose(key, hours=6, once=True)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.assertEqual(self.b.engine.respawns.plan(key).once, WAITING)
        before = self.a.engine.respawns.plan(key)
        self.b.engine.respawns.store.change(key, lambda plan: replace(plan, once=NO, once_run=""))   # done there
        self.move(self.b, self.a, epoch)
        store, world = self.a.engine.respawns.store, self.record(self.a, self.world_id)
        self.assertEqual((store.get(key).hours, store.get(key).once), (6, NO))
        store.change(key, lambda _plan: before)                # as if the first try had stopped before this
        path = max((self.b.folder / "out").rglob("*.sharever-world"), key=lambda found: found.stat().st_mtime)
        package = world_handoff.read_package(path)
        self.assertIsNotNone(self.a.engine._adopt(world, package))
        self.assertEqual((store.get(key).hours, store.get(key).once), (6, NO))
        store.change(key, lambda _plan: before)                # this PC's own package from 0.5.3 says nothing
        old = replace(package, play={name: value for name, value in package.play.items() if name != PACKAGE_KEY})
        self.assertIsNotNone(self.a.engine._adopt(world, old))
        self.assertEqual(store.get(key).once, WAITING)

    def test_the_rest_of_a_hand_written_list_stays(self):
        self.play(self.a, self.world_id)
        world, configs = self.record(self.a, self.world_id), WorldConfigs(self.a.install)
        for raw in (f"# friends\r\n{ALICE} // the first\r\n{BOB}\r\n".encode(),
                    f"# friends\n{ALICE} // the first\n{BOB}\n".encode("utf-16")):
            configs.write_access(web_owner(self.world_id), ADMINS, raw)
            self.assertEqual([row.ref for row in rows(world, (), None)], [ME, ALICE, BOB])
            change(world, BOB, False, None)
            change(world, CAROL, True, None)
            self.assertEqual(configs.read_access(web_owner(self.world_id), ADMINS),
                             f"# friends\r\n{ALICE} // the first\r\n{CAROL}\r\n".encode())

    def test_who_is_listed_and_nothing_shows_a_steam_id(self):
        self.play(self.a, self.world_id)
        world = self.record(self.a, self.world_id)
        change(world, BOB, True, None)
        found = rows(world, [(CAROL, "Rex"), (ALICE, "Me In Game")], int(ALICE))
        self.assertEqual([(row.name, row.on, row.you) for row in found],
                         [("You", False, True), (ingame_admins.NAMELESS, True, False), ("Rex", False, False)])
        self.assertNotIn("7656119", repr(found))
        with self.assertRaises(PrepareError) as refused:
            change(world, ME, True, None)
        self.assertEqual(str(refused.exception), NO_STEAM)

    def test_a_full_list_says_so_and_keeps_what_it_has(self):
        self.play(self.a, self.world_id)
        world, configs = self.record(self.a, self.world_id), WorldConfigs(self.a.install)
        full = ids(*(f"765611980000{index:05}" for index in range(100, 100 + ingame_admins.ADMIN_LIMIT)))
        configs.write_access(web_owner(self.world_id), ADMINS, full)
        with self.assertRaises(PrepareError):
            change(world, ALICE, True, None)
        self.assertEqual(configs.read_access(web_owner(self.world_id), ADMINS), full)


class UpgradeTests(SetsCase):
    """0.5.1 had one list for all web worlds, and someone is on it. It goes to the world it was last for; the
    player's own Steam account (ALICE) keeps its right in the other worlds they created."""

    record, admins = PerWorldTests.record, PerWorldTests.admins
    file = "server/ShooterGame/Saved/AllowedCheaterSteamIDs.txt"

    def setUp(self):
        super().setUp()
        self.steam = int(ALICE)
        self.enterContext(patch("sharever_connect.ark_join.active_steam_account", lambda: self.steam))

    def owns(self, *worlds, role="owner"):
        """sharever.app's list of worlds arrives, as HostingJobs.note_worlds takes it in."""
        admin_sources.note_owned(self.a.engine.path.parent, [{"worldId": world, "role": role} for world in worlds])
        self.a.engine.keep_creators()

    def listed(self, *people):
        (self.a.install / self.file).write_bytes(ids(*people))

    def shared(self, *, local=False):
        """This PC after the update, before any start: two web worlds and a shared list with one person."""
        other = self.other()
        self.play(self.a, other)
        self.play(self.a, self.world_id)
        self.as_051(self.a, self.world_id)
        (self.a.install / self.file).write_bytes(ALICE.encode())   # by hand: no line end
        if local:
            configs = WorldConfigs(self.a.install)
            configs._switch(STUDIO, local_owner(LOCAL), [None] * 4, None)
        self.restart(self.a)
        return other

    def on(self, world_id, me=int(ALICE)):
        return [(row.name, row.on) for row in rows(self.record(self.a, world_id), [(BOB, "Rex")], me)]

    def test_a_creator_keeps_their_right_in_each_of_their_worlds(self):
        for local in (False, True):
            with self.subTest(local_world_on_disk=local):
                other = self.shared(local=local)
                self.owns(self.world_id, other)
                for world_id in (self.world_id, other):
                    self.assertEqual(self.on(world_id), [("You", True), ("Rex", False)], "shown before any start")
                    self.assertEqual(self.on(world_id, None)[1], (ingame_admins.NAMELESS, True), "Steam is closed")
                for world_id in (other, self.world_id, other):
                    self.play(self.a, world_id)
                    self.assertEqual(self.admins(self.a).split(), [ALICE.encode()], "ARK reads it at the start")
                    self.assertEqual(self.on(world_id)[0], ("You", True))
                change(self.record(self.a, other), ME, False, int(ALICE))
                self.play(self.a, other)
                self.assertEqual(self.admins(self.a), b"")
                self.play(self.a, self.world_id)
                self.assertEqual(self.admins(self.a), ALICE.encode(), "taken back in one world, kept in the other")
                self.play(self.a, other)
                self.assertEqual((self.admins(self.a), self.on(other)[0]), (b"", ("You", False)))
                shutil.rmtree(self.a.install / "configs")
                shutil.rmtree(self.a.install / "studio")
                for index in (0, 1):
                    self.a.ini(index).unlink(missing_ok=True)

    def test_a_friends_world_gets_nobody_from_the_shared_list(self):
        for known in (False, True):
            with self.subTest(known=known):
                other = self.shared()
                self.listed(ALICE, BOB)
                (self.a.install / "server/ShooterGame/Binaries/Win64").mkdir(parents=True, exist_ok=True)
                (self.a.install / "server/ShooterGame/Binaries/Win64/BanList.txt").write_bytes(ids(CAROL))
                if known:
                    self.owns(self.world_id, other, role="player")
                restore_access(self.record(self.a, other), {"bans": [], "admins": [CAROL]}, shared=True)
                configs = WorldConfigs(self.a.install)
                self.assertEqual(configs.read_access(web_owner(other), ADMINS), ids(CAROL))
                self.assertIsNone(configs.read_access(web_owner(other), BANS))
                self.play(self.a, other)
                self.assertEqual(self.admins(self.a), ids(CAROL))
                self.play(self.a, self.world_id)
                self.assertEqual(self.admins(self.a), ids(ALICE, BOB), "the world it was for has it whole")
                shutil.rmtree(self.a.install / "configs")
                shutil.rmtree(self.a.install / "studio")

    def test_only_the_creators_own_account_goes_to_their_other_worlds(self):
        other = self.shared()
        self.listed(BOB, ALICE)
        self.owns(other)
        self.assertEqual(self.on(other), [("You", True), ("Rex", False)])
        self.assertEqual(self.on(self.world_id), [("You", True), ("Rex", True)])

    def test_with_steam_closed_nobody_is_given_it_and_the_creator_gets_it_once_steam_is_signed_in(self):
        other = self.shared()
        self.listed(BOB, ALICE)
        self.steam = None
        self.owns(other)
        self.a.engine.keep_creators_later()
        self.assertEqual(self.on(other), [("You", False), ("Rex", False)], "nobody is let in on a guess")
        admin_sources.take(self.record(self.a, other), [CAROL], mine=True)
        self.steam = int(ALICE)
        self.a.engine.keep_creators_later()
        self.assertEqual(self.on(other), [("You", True), (ingame_admins.NAMELESS, True), ("Rex", False)])
        self.play(self.a, other)
        self.assertEqual(sorted(self.admins(self.a).split()), sorted(ids(ALICE, CAROL).split()))
        with patch.object(self.a.engine, "keep_creators") as again:
            self.a.engine.keep_creators_later()
        again.assert_not_called()

    def test_a_start_with_steam_closed_leaves_it_for_the_next_start(self):
        other = self.shared()
        self.listed(BOB, ALICE)
        self.steam = None
        self.owns(other)
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), b"")
        self.play(self.a, self.world_id)
        self.steam = int(ALICE)
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), ids(ALICE))

    def test_whose_world_it_is_becomes_known_only_after_a_start(self):
        other = self.shared()
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), b"", "nobody is let in on a guess")
        self.steam = int(CAROL)
        self.owns(other)
        self.assertEqual(self.on(other)[0], ("You", False), "someone else is signed in to Steam")
        self.steam = int(ALICE)
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), ids(ALICE))
        change(self.record(self.a, other), ME, False, int(ALICE))
        self.owns(self.world_id, other)
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), b"", "taken back is taken back")

    def test_a_right_the_creator_chose_not_to_have_isnt_given_later(self):
        other = self.shared()
        change(self.record(self.a, other), ME, True, int(ALICE))
        change(self.record(self.a, other), ME, False, int(ALICE))
        self.owns(other)
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), b"")

    def test_a_disk_error_while_keeping_it_leaves_it_for_the_next_start(self):
        other = self.shared()
        with patch.object(WorldConfigs, "write_access", side_effect=OSError(28, "full")), \
                self.assertLogs("sharever_connect.ark_hosting", "WARNING") as logs:
            self.owns(other)
        self.assertNotIn(ALICE, " ".join(logs.output))
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), ids(ALICE))

    def test_a_change_before_the_first_start_is_that_worlds_only(self):
        other = self.shared()
        self.owns(self.world_id, other)
        change(self.record(self.a, other), BOB, True, None)
        change(self.record(self.a, self.world_id), ME, False, int(ALICE))
        self.assertEqual((self.on(other), self.on(self.world_id)),
                         ([("You", True), ("Rex", True)], [("You", False), ("Rex", False)]))
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), ids(ALICE, BOB))
        self.play(self.a, self.world_id)
        self.assertEqual(self.admins(self.a), b"")

    def test_a_save_from_an_older_connect_doesnt_empty_it(self):
        """The world was on a friend's PC that still has one list for everything: it isn't about this world."""
        other = self.shared()
        self.owns(self.world_id, other)
        world, configs = self.record(self.a, other), WorldConfigs(self.a.install)
        restore_access(world, {"bans": [CAROL], "admins": [BOB]}, shared=True)
        self.assertEqual(self.on(other), [("You", True), ("Rex", True)])
        self.assertEqual(configs.read_access(web_owner(other), BANS), ids(CAROL))
        self.assertEqual(self.on(self.world_id), [("You", True), ("Rex", False)])
        restore_access(world, {"bans": [], "admins": [BOB]}, shared=True)
        self.assertEqual(self.on(other), [("You", True), ("Rex", True)], "the same import, tried again")
        self.play(self.a, other)
        self.assertEqual(self.admins(self.a), ids(ALICE, BOB))
        restore_access(world, {"bans": [], "admins": [BOB]}, shared=True)
        self.assertEqual(self.on(other), [("You", False), ("Rex", True)], "after a start the list is this world's own")

    def test_an_import_that_stops_between_the_two_lists_loses_nobody(self):
        other = self.shared()
        self.owns(self.world_id, other)
        world, write = self.record(self.a, other), WorldConfigs.write_access
        for stops_at in (BANS, ADMINS):
            def full(configs, owner, name, data, stops_at=stops_at):
                if name == stops_at:
                    raise OSError(28, "There is not enough space on the disk")
                write(configs, owner, name, data)

            with patch.object(WorldConfigs, "write_access", full), self.assertRaises(OSError):
                restore_access(world, {"bans": [CAROL], "admins": []}, shared=True)
        restore_access(world, {"bans": [CAROL], "admins": []}, shared=True)
        self.assertEqual(self.on(other)[0], ("You", True))

    def test_a_list_kept_for_this_world_elsewhere_counts_as_it_is(self):
        other = self.shared()
        restore_access(self.record(self.a, other), {"bans": [], "admins": []})
        self.assertEqual(self.on(other), [("You", False), ("Rex", False)], "taken back there stays taken back")

    def back_from_a_friend(self, *, older):
        """The world is on a friend's PC while this one is updated, then comes back through the real import."""
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        self.stopped(self.a)
        self.as_051(self.a, self.world_id)
        (self.a.install / self.file).write_bytes(ALICE.encode())
        self.restart(self.a)
        self.a.crew.engine = self.a.sender.engine = self.a.engine
        self.host(self.b, epoch)
        own = (lambda world: None) if older else world_handoff.world_config.own_settings
        with patch.object(world_handoff.world_config, "own_settings", own):
            epoch = self.move(self.b, self.a, epoch, b"on-b")
        shown = self.on(self.world_id)[0]
        self.host(self.a, epoch)
        return shown, self.admins(self.a)

    def test_the_world_comes_back_from_a_friend_with_051(self):
        self.assertEqual(self.back_from_a_friend(older=True), (("You", True), ids(ALICE)))

    def test_the_world_comes_back_from_a_friend_with_a_list_per_world(self):
        self.assertEqual(self.back_from_a_friend(older=False), (("You", False), b""))


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        paths = Paths(Path(folder.name))
        paths.create()
        root = paths.state / "hosting"
        root.mkdir(exist_ok=True)
        self.jobs = HostingJobs(paths, SimpleNamespace(), self.app)
        self.jobs.timer.stop()
        self.app.processEvents()
        self.jobs.worker.submit(lambda: None).result(timeout=20)   # after its first look at this PC's worlds
        self.jobs.engine.observe = lambda: None
        self.addCleanup(self.jobs.deleteLater)
        self.addCleanup(self.jobs.close)
        self.jobs.evidence = Evidence(phase=Phase.STOPPED)
        self.world = World(uuid.UUID(WORLD).hex, "TheIsland", "Crew Island", str(root), studio=True, managed_epoch=2)
        self.jobs.engine.worlds[self.world.key] = self.world
        self.answers = []

    def answer(self, sent):
        self.assertTrue(sent)
        for _ in range(1000):
            if self.answers:
                return self.answers.pop()
            time.sleep(0.01)       # QTest.qWait would keep the GIL from the worker
            self.app.processEvents()
        self.fail("no answer")

    def done(self, result, problem):
        self.answers.append((result, problem))

    def test_the_list_of_worlds_brings_the_creators_right(self):
        seen = []
        self.jobs.engine.keep_creators = lambda: seen.append(admin_sources.is_owner(self.jobs.engine.path.parent, WORLD))
        self.jobs.engine.note_hosted = seen.append
        self.jobs.note_worlds([{"worldId": WORLD, "role": "owner", "hostIsThisDevice": True},
                               {"worldId": str(uuid.uuid4()), "role": "member", "hostIsThisDevice": False}])
        self.jobs.worker.submit(lambda: None).result(timeout=20)
        self.assertEqual(seen, [[WORLD], True], "and which worlds this PC hosted last")

    def test_each_look_at_the_server_tries_the_creators_right_again(self):
        seen = []
        self.jobs.engine.keep_creators_later = lambda: seen.append(True)
        self.app.processEvents()   # its first look is answered: the next one may begin
        self.assertEqual(self.jobs.pending, 0)
        self.jobs.poll()
        self.jobs.worker.submit(lambda: None).result(timeout=20)
        self.assertEqual(seen, [True])

    def test_give_read_and_take_back(self):
        with patch.object(hosting_panel, "active_steam_account", return_value=int(ALICE)):
            self.assertEqual(self.answer(self.jobs.set_ingame_admin(WORLD, ME, True, self.done)), (None, ""))
            found, problem = self.answer(self.jobs.ingame_admins(WORLD, [(BOB, "Rex")], self.done))
            self.assertEqual(([(row.name, row.on) for row in found], problem), ([("You", True), ("Rex", False)], ""))
            self.answer(self.jobs.set_ingame_admin(WORLD, ME, False, self.done))
            found, _ = self.answer(self.jobs.ingame_admins(WORLD, (), self.done))
        self.assertEqual([row.on for row in found], [False])

    def test_a_world_another_pc_took_over_isnt_changed_here(self):
        self.assertTrue(self.jobs.has_world_here(WORLD))
        self.jobs.engine._retired_epochs[WORLD] = 2
        self.assertFalse(self.jobs.has_world_here(WORLD))
        _, problem = self.answer(self.jobs.set_ingame_admin(WORLD, BOB, True, self.done))
        self.assertEqual(problem, ingame_admins.MOVED)

    def test_the_confirmed_steam_account_is_kept_in_your_own_world_only(self):
        from sharever_connect import admin_sources
        folder, configs = self.jobs.engine.path.parent, WorldConfigs(self.world.install)
        for role, wanted in (("player", None), ("owner", ALICE)):
            admin_sources.note_owned(folder, [{"worldId": WORLD, "role": role}])
            self.assertTrue(self.jobs.confirm_creator(WORLD, ALICE))
            self.jobs.worker.submit(lambda: None).result(timeout=20)
            found = admin_sources.read(configs, web_owner(WORLD))
            self.assertEqual(found.me if found is not None else None, wanted)
        self.jobs.engine._retired_epochs[WORLD] = 2
        self.assertFalse(self.jobs.confirm_creator(WORLD, BOB))

    def test_your_steam_account_is_the_one_signed_in_now_and_steams_files_are_never_read(self):
        for account in (int(ALICE), None):
            with patch.object(hosting_panel, "active_steam_account", return_value=account), \
                    patch("sharever_connect.game_discovery.read_vdf", side_effect=AssertionError("Steam's file")):
                self.assertEqual(self.answer(self.jobs.own_steam_id(self.answers.append)), account)
        code = Path(hosting_panel.__file__).parent
        self.assertEqual([path.name for path in code.rglob("*.py") if "loginusers" in path.read_text("utf-8")], [])

    def test_a_disk_error_logs_its_kind_only(self):
        with patch.object(ingame_admins, "change", side_effect=OSError(f"C:/x/{BOB}")), \
                self.assertLogs("sharever_connect", logging.WARNING) as logs:
            _, problem = self.answer(self.jobs.set_ingame_admin(WORLD, BOB, True, self.done))
        self.assertIn("Try again", problem)
        self.assertNotIn(BOB, " ".join(logs.output) + problem)

    def test_a_start_under_way_is_waited_for(self):
        self.jobs.busy = True
        self.assertFalse(self.jobs.set_ingame_admin(WORLD, BOB, True, self.done))
        self.jobs.busy = False


class FakePanel:
    """The hosting panel's three calls, with a list that really changes."""

    def __init__(self, on=(), here=True, steam=ALICE):
        self.on, self.here, self.steam, self.free, self.problem = set(on), here, steam, True, ""
        self.confirmed = []

    def has_world_here(self, world_id):
        return self.here

    def ingame_admins(self, world_id, players, callback):
        if self.free:
            listed = [ingame_admins.AdminRow("You", ME in self.on, ME, True)]
            listed += [ingame_admins.AdminRow(name, sid in self.on, sid) for sid, name in players]
            callback(tuple(listed), "")
        return self.free

    def set_ingame_admin(self, world_id, ref, on, callback):
        if not self.free:
            return False
        if not self.problem:
            (self.on.add if on else self.on.discard)(ref)
        callback(None, self.problem)
        return True

    def own_steam_id(self, callback):
        callback(self.steam)
        return True

    def confirm_creator(self, world_id, steam_id):
        self.confirmed.append((world_id, steam_id))
        return True

    by_hand = ()   # beside sharever.app's list: AdminRow

    def admins_by_hand(self, world_id, players, callback):
        callback(tuple(row for row in self.by_hand if row.ref not in self.gone), "")
        return True

    @property
    def gone(self):
        return {ref for ref in (row.ref for row in self.by_hand) if ref not in self.on}


class TabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    NOT_THERE = (None, "Not found.", "not_found")

    def tab(self, panel, *, role="owner", site=NOT_THERE, seen=((BOB, "Rex", 5.0),), **web):
        self.social = PeopleSocial((OWNER, ADMIN, PLAYER))
        self.social.replies["worlds/in-game-admins"] = site
        self.toasts, self.seen = [], list(seen)
        tab = WorldPeopleTab(("web", {"worldId": WORLD, "role": role, **web}), self.social, self.social.call,
                             lambda *a: self.toasts.append(a), ingame=panel)
        tab.players = SimpleNamespace(key=WORLD, history=SimpleNamespace(before=lambda key: self.seen))
        tab.load_game()
        self.addCleanup(tab.close)
        return tab

    def sent(self, path):
        return [body for called, body in self.social.calls if called == path]

    def test_the_creator_gives_and_takes_rights_on_the_pc_that_has_the_world(self):
        panel = FakePanel()
        tab = self.tab(panel)
        self.assertEqual(set(tab.toggles), {ME, BOB})
        tab.toggles[ME].click()
        tab.toggles[BOB].click()
        self.assertEqual(panel.on, {ME, BOB})
        self.assertEqual(self.toasts[-1][0], "Rex is an admin in ARK from the next start")
        self.assertTrue(tab.toggles[BOB].isChecked())
        tab.toggles[ME].click()
        self.assertEqual((panel.on, self.toasts[-1][0]), ({BOB}, "You are not an admin in ARK from the next start"))
        self.assertEqual(self.toasts[-1][1], world_people.LATER_THERE, "a save packed already keeps its list")
        tab.set_running(True)
        tab.toggles[ME].click()
        self.assertEqual(self.toasts[-1][1], "", "its next save takes the change along")
        self.assertIn(world_people.GAME_ABOUT, " ".join(tips(tab.game_frame)))
        self.assertNotIn("7656119", " ".join(texts(tab)))

    def test_a_change_that_failed_shows_what_is_saved(self):
        panel = FakePanel()
        panel.problem = NO_STEAM
        tab = self.tab(panel)
        tab.toggles[ME].click()
        self.assertEqual(self.toasts[-1][1:], (NO_STEAM, "error"))
        self.assertFalse(tab.toggles[ME].isChecked())
        panel.free = False
        tab.toggles[BOB].click()
        self.assertEqual(self.toasts[-1][1], world_people.GAME_BUSY)
        self.assertFalse(tab.toggles[BOB].isChecked())
        self.assertTrue(tab.toggles[BOB].isEnabled())

    def test_a_sharever_admin_and_a_player_only_see_who_it_is(self):
        for role in ("admin", "player"):
            tab = self.tab(FakePanel(on={BOB}), role=role)
            self.assertFalse(tab.toggles)
            shown = texts(tab.game_frame)
            self.assertIn("Rex", shown)
            self.assertNotIn("You", shown)
            self.assertTrue(any(world_people.GAME_READ_ONLY in tip for tip in tips(tab.game_frame)))

    def test_without_the_world_here_nothing_pretends(self):
        self.assertTrue(self.tab(None).game_frame.isHidden())
        self.assertTrue(self.tab(FakePanel(here=False), role="player").game_frame.isHidden(), "nothing to say to them")
        for panel, web in ((FakePanel(here=False), {}),
                           (FakePanel(), {"hostDeviceId": "d-2", "hostIsThisDevice": False})):
            tab = self.tab(panel, **web)
            self.assertFalse(tab.toggles)
            self.assertIn(f"{world_people.GAME_ELSEWHERE} {world_people.GAME_BRING}", texts(tab.game_frame))

    def test_a_start_under_way_and_then_the_list(self):
        panel = FakePanel()
        panel.free = False
        tab = self.tab(panel)
        self.assertIn(world_people.GAME_BUSY, texts(tab.game_frame))
        panel.free = True
        tab.set_running(True)
        self.assertEqual(set(tab.toggles), {ME, BOB})
        self.seen.insert(0, (CAROL, "Newcomer", 9.0))
        tab.set_running(True)
        self.assertIn(CAROL, tab.toggles, "who plays now is there without opening the tab again")

    def test_many_players_are_folded(self):
        tab = self.tab(FakePanel(on={f"p{10}"}), seen=[(f"p{index}", f"Player {index}", 1.0) for index in range(20)])
        self.assertEqual(len(tab.toggles), 2 + world_people.GAME_FIRST)
        self.assertIn("p10", tab.toggles, "an admin is never folded away")
        tab.show_all_game()
        self.assertEqual(len(tab.toggles), 21)

    def test_todays_site_has_no_such_route(self):
        """The two routes through the real client: a 404 leaves the list to this PC."""
        from sharever_connect.parity import IN_GAME
        from sharever_connect.social import SocialClient, SocialError
        from tests.fake_parity_server import FakeParityServer
        client = SocialClient("https://site.example", lambda: "t" * 40, opener=FakeParityServer())
        for path, body in (("worlds/in-game-admins", {"worldId": WORLD}),
                           ("worlds/in-game-admin", {"worldId": WORLD, "userId": "u-1", "admin": True})):
            self.assertIn(path, IN_GAME)
            with self.assertRaises(SocialError) as refused:
                client.parity(path, body)
            self.assertEqual((refused.exception.status, refused.exception.code), (404, "not_found"))

    # Once sharever.app has the two routes
    PEOPLE = [{"userId": "u-3", "displayName": "Csaba", "admin": False, "steamIdSet": True},
              {"userId": "u-1", "displayName": "Ábel", "admin": False, "steamIdSet": True, "you": True},
              {"userId": "u-2", "displayName": "Bea", "admin": False, "steamIdSet": False}]

    def site(self, **you):
        people = [{**person, **(you if person.get("you") else {})} for person in self.PEOPLE]
        return {"people": people}, None, None

    def test_with_the_site_it_works_from_any_pc(self):
        tab = self.tab(FakePanel(here=False), site=self.site())
        self.assertEqual(list(tab.toggles), ["u-2", "u-3"], "the creator always is one")
        self.assertTrue(tab.toggles["u-2"].isEnabled(), "their Steam account can come later")
        tab.toggles["u-3"].click()
        self.assertEqual(self.sent("worlds/in-game-admin"), [{"worldId": WORLD, "userId": "u-3", "admin": True}])
        self.assertFalse(tab.toggles["u-3"].isChecked(), "shown as Sharever says it is, not as clicked")
        self.assertEqual(self.sent("worlds/steam-id"), [])

    def test_someone_invited_just_now_can_be_made_an_admin_at_once(self):
        """24 Dec walk: they stood under Who can join, but in this card only after the page was opened again."""
        tab = self.tab(FakePanel(), site=self.site())
        asked = len(self.sent("worlds/in-game-admins"))
        members = tab.members
        tab.loaded(SimpleNamespace(members=members, privacy="", crew_id="", crew_name=""), None)
        self.assertEqual(len(self.sent("worlds/in-game-admins")), asked, "nobody new: not asked again")
        tab.loaded(SimpleNamespace(members=(*members, Person("u-new", "Nóra", "nora", "player")), privacy="",
                                   crew_id="", crew_name=""), None)
        self.assertEqual(len(self.sent("worlds/in-game-admins")), asked + 1)

    def test_who_was_added_on_this_pc_is_shown_and_can_be_removed(self):
        panel = FakePanel(on=(CAROL,))
        panel.by_hand = (ingame_admins.AdminRow("Rex", True, CAROL),)
        tab = self.tab(panel, site=self.site(owner=True, admin=True))
        self.assertIn(world_people.BY_HAND, texts(tab.list_frame))
        self.assertEqual(tips(tab.list_frame).count(world_people.BY_HAND_ABOUT), 1)
        next(found for found in tab.list_frame.findChildren(QPushButton) if found.text() == "Remove").click()
        self.assertEqual(panel.on, set())
        self.assertEqual(self.toasts[-1][0], "Rex is not an admin in ARK from the next start")
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # the rows the change took away
        self.assertFalse(world_people.BY_HAND in texts(tab.list_frame))
        panel.on.add(CAROL)
        self.assertNotIn(world_people.BY_HAND, texts(self.tab(panel, role="player", site=self.site()).list_frame))

    def test_a_steam_account_is_sent_only_by_a_press_of_the_button(self):
        self.tab(FakePanel())
        self.assertEqual(self.sent("worlds/steam-id"), [], "a site without the route is told nothing")
        panel = FakePanel()
        tab = self.tab(panel, site=self.site(steamIdSet=False))
        self.assertEqual(self.sent("worlds/steam-id"), [], "opening the tab sends nothing")
        self.steam_button(tab).click()
        self.assertEqual(self.sent("worlds/steam-id"), [{"worldId": WORLD, "steamId": ALICE}])
        self.assertEqual(panel.confirmed, [(WORLD, ALICE)])
        self.assertNotIn(ALICE, " ".join(texts(tab)))
        panel = FakePanel()
        others = [{**person, "you": person["userId"] == "u-3", "admin": True, "steamIdSet": False} for person in self.PEOPLE]
        tab = self.tab(panel, role="player", site=({"people": others}, None, None))
        self.steam_button(tab).click()
        self.assertEqual((self.sent("worlds/steam-id"), panel.confirmed), ([{"worldId": WORLD, "steamId": ALICE}], []))

    def steam_button(self, tab):
        return next(found for found in tab.list_frame.findChildren(QPushButton) if found.text() == world_people.ADD_MINE)

    def test_a_steam_account_that_wasnt_saved_is_never_taken_for_confirmed(self):
        panel = FakePanel()
        tab = self.tab(panel, site=self.site(steamIdSet=False))
        self.social.replies["worlds/steam-id"] = (None, "Try again in a moment.", "network")
        self.steam_button(tab).click()
        self.assertEqual((panel.confirmed, self.toasts[-1][1]), ([], "Try again in a moment."))

    def test_a_lost_connection_never_turns_into_this_pcs_list(self):
        panel = FakePanel(on={BOB})
        tab = self.tab(panel, site=self.site())
        self.social.available = False
        tab.load_game()
        self.assertFalse(tab.toggles, "what is changed on this PC now would be undone by Sharever's list")
        self.assertIn(world_people.NOT_CONNECTED, texts(tab.list_frame))
        self.assertTrue(tab.game_again.isActive())
        with patch.object(tab, "isVisible", return_value=True):
            tab.ask_game_again()
            self.assertFalse(tab.toggles)
            self.social.available = True
            tab.ask_game_again()
        self.assertEqual(list(tab.toggles), ["u-2", "u-3"])
        self.assertFalse(tab.game_again.isActive())
        self.assertNotIn(world_people.NOT_CONNECTED, texts(tab.list_frame))

    def test_only_a_real_not_there_answer_leaves_the_list_to_this_pc(self):
        for code in ("bad_answer", "server_error", "unauthorized", "network", None):
            tab = self.tab(FakePanel(on={BOB}), site=(None, "Something went wrong.", code))
            self.assertFalse(tab.toggles, code)
            self.assertIn("Something went wrong.", texts(tab.list_frame))
            self.assertIs(tab.game_again.isActive(), code == "network")
        for code in ("not_there", "not_found", "invalid_request"):
            self.assertEqual(set(self.tab(FakePanel(), site=(None, "No.", code)).toggles), {ME, BOB}, code)

    def test_not_there_is_the_status_whatever_word_comes_with_it(self):
        from sharever_connect.social import SocialError
        from sharever_connect.social_qt import SocialModel
        for path, status, wanted in (("worlds/in-game-admins", 404, "not_there"), ("worlds/in-game-admins", 501, "not_there"),
                                     ("worlds/in-game-admins", 500, "odd"), ("worlds/members", 404, "odd")):
            answers = []
            model = SimpleNamespace(features=SimpleNamespace(settled=True), _probe=lambda: None,
                                    _submit=lambda work, done, read=False, error=SocialError("odd", status): done(None, error))
            SocialModel.call(model, path, {}, lambda *answer: answers.append(answer))
            self.assertEqual(answers[0][2], wanted, (path, status))

    def test_a_site_that_doesnt_answer_offers_to_try_again_and_changes_nothing_here(self):
        tab = self.tab(FakePanel(), site=(None, "Connect couldn’t reach Sharever.", "network"))
        self.assertFalse(tab.toggles)
        self.assertIn("Connect couldn’t reach Sharever.", texts(tab.list_frame))


if __name__ == "__main__":
    unittest.main()
