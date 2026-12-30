"""Go back to this save, for everyone (29 Dec, the owner): the world was put back to 02:00, but the crew kept the 02:03
save as the newest one. A start on their PC, or one here by the crew's way, would have brought the undone save back."""

import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QLabel

from sharever_connect import world_handoff, world_saves
from sharever_connect.crew_hosting import CANCELLED, GETTING_READY, CrewHosting
from sharever_connect.hosting_panel import HostingJobs
from sharever_connect.replication import ReplicaSender, ReplicaStore
from sharever_connect.save_reports import SaveReports
from sharever_connect.views.damaged_save import copy_clock
from sharever_connect.views.world_overview import local_words
from sharever_connect.views.world_saves_tab import HERE, LEFT, Rail, when_words
from sharever_connect.views.worlds import back_at, back_line
from tests.layout_fit import problems
from tests.test_crew_checkpoints import Device, Offers
from tests.test_crew_hosting import run_now
from tests.test_damaged_save import evidence
from tests.test_go_back import KEY, MAP, WORLD_ID, Base, fake, write
from tests.test_ui import settle_reads
from tests.test_world_saves_tab import SavesTabTests


class Host(Base):
    """This PC hosted a crew world, saved and stopped it, and its last save went to the crew."""
    studio = True

    def setUp(self):
        super().setUp()
        self.clock = [0.0]
        self.offers, self.device = Offers(), Device("a")
        self.reports = SaveReports(self.device)
        self.sender = ReplicaSender(self.host, self.offers, self.root / "sent", run_now, now=lambda: self.clock[0])
        self.sender.recovered, self.sender.reports = True, self.reports
        self.good, _ = world_saves.take(self.world, "automatic")
        self.host.run = SimpleNamespace(world=KEY)
        self.sender.tick(evidence(True, "PLAYING"))
        write(self.world, "TheIsland.ark", MAP + b"the dinos died")
        self.undone, _ = world_saves.take(self.world, "pre-stop")
        self.host.run = None
        self.tick()
        self.assertEqual(self.sender.packed[WORLD_ID], (4, self.undone.seq))
        self.listed = dict(self.sender.latest[WORLD_ID])   # what sharever.app names as the world's newest save

    def tick(self, turns=4):
        for _ in range(turns):
            self.clock[0] += 5
            self.sender.tick(evidence(False, "STOPPED"))
            self.sender.seed_tick(None)
            self.reports.tick()

    def go_back(self):
        with self.unlocked():
            return self.host.go_back(self.world.key, self.good.seq)

    def live(self):
        return (self.world.directory / "TheIsland.ark").read_bytes()


class SentTests(Host):
    def test_the_save_gone_back_to_goes_to_the_crew_at_once(self):
        offered, reported = len(self.offers.offered), len(self.device.reports)
        self.go_back()
        self.sender.went_back(self.world.key)
        self.assertTrue(self.sender.unsent(WORLD_ID))
        self.tick()
        self.assertFalse(self.sender.unsent(WORLD_ID))
        newest = world_saves.snapshots(self.world)[-1]
        self.assertEqual(self.sender.packed[WORLD_ID], (4, newest.seq))
        self.assertNotEqual(self.sender.latest[WORLD_ID]["sha256"], self.listed["sha256"])
        self.assertEqual(len(self.device.reports), reported + 1, "sharever.app hears of it once")
        self.assertEqual(self.device.reports[-1]["sha256"], self.sender.latest[WORLD_ID]["sha256"])
        self.assertEqual([item[0] for item in self.offers.offered[offered:]], [newest.seq], "and the crew is offered it once")
        self.assertGreater(newest.seq, self.undone.seq, "a crew PC with the undone save takes it")

    def test_a_save_and_stop_alone_is_sent_as_before(self):
        self.tick(10)
        self.assertEqual([item[0] for item in self.offers.offered], [self.undone.seq])
        self.assertEqual(len(self.device.reports), 1)

    def test_a_world_another_pc_hosts_now_isnt_sent(self):
        self.go_back()
        with patch.object(self.host, "_epoch_retired", return_value=True):
            self.sender.went_back(self.world.key)
            self.assertFalse(self.sender.unsent(WORLD_ID))
            self.tick()
        self.assertEqual(self.sender.packed[WORLD_ID], (4, self.undone.seq))

    def test_the_step_tells_when_it_is_done_and_not_when_it_failed(self):
        jobs = SimpleNamespace(preparation=SimpleNamespace(busy=False), active=lambda: False, engine=self.host,
                               went_back=Mock(), submit=lambda run, action: run() or True)
        with self.unlocked():
            HostingJobs.go_back(jobs, KEY, self.good.seq)
        key, saved = jobs.went_back.emit.call_args[0]
        self.assertEqual((key, saved.seq), (KEY, self.good.seq))
        jobs.went_back.reset_mock()
        with self.unlocked(), self.assertRaises(Exception):
            HostingJobs.go_back(jobs, KEY, 999)
        jobs.went_back.emit.assert_not_called()

    def test_overview_says_where_it_is_until_the_next_save(self):
        jobs = SimpleNamespace(snapshots=lambda key: world_saves.snapshots(self.world))
        facts = HostingJobs._world_facts(jobs, self.world)
        self.assertNotIn("back", facts)
        self.go_back()
        facts = HostingJobs._world_facts(jobs, self.world)
        self.assertEqual(facts["back"], self.good.created_at)
        self.assertEqual(facts["saved"], world_saves.epoch_seconds(self.good.created_at))
        view = SimpleNamespace(ctx=SimpleNamespace(hosting=SimpleNamespace(world_facts=lambda _world: facts)),
                               web=SimpleNamespace(by_id=dict),
                               truth=lambda *_: SimpleNamespace(players=10, mods=0))
        with patch("sharever_connect.views.worlds.deleted_on_web", return_value=True):
            self.assertEqual(local_words(view, self.world)["Saves"], back_at(self.good.created_at))
        path = write(self.world, "TheIsland.ark", MAP + b"played on")
        later = datetime.now().timestamp() + 60
        os.utime(path, (later, later))
        facts = HostingJobs._world_facts(jobs, self.world)
        self.assertNotIn("back", facts)
        self.assertAlmostEqual(facts["saved"], later, delta=1)

    def test_pressed_again_it_copies_nothing(self):
        self.go_back()
        count = len(world_saves.snapshots(self.world))
        newest = world_saves.snapshots(self.world)[-1]
        self.assertEqual(newest.back_to, (self.good.seq, self.good.created_at))
        self.assertEqual(self.go_back().seq, self.good.seq)
        self.assertEqual(len(world_saves.snapshots(self.world)), count)
        write(self.world, "TheIsland.ark", MAP + b"changed since")
        self.go_back()
        self.assertEqual(self.live(), MAP, "files that changed since are put back")


class StartHereTests(Host):
    """The start by the crew's way (CrewHosting.start_here) with sharever.app still naming the undone save."""

    def setUp(self):
        super().setUp()
        self.claims = []
        self.social = SimpleNamespace(available=True, crew=True, claim_host=self.claim)
        self.waits = []
        self.crew = CrewHosting(self.host, ReplicaStore(self.root / "replicas"), lambda: self.root / "install", run_now,
                                self.social, spawn=lambda work, done: self.waits.append(done), now=lambda: self.clock[0])
        self.crew.sender = self.sender
        self.answers = []

    def claim(self, world_id, continue_from_last, callback, holds=None):
        self.claims.append(holds)
        callback(4, None, None)
        return True

    def start(self):
        with self.unlocked():
            started = self.crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), latest=self.listed)
        self.assertTrue(started)

    def wait(self):
        with self.unlocked():
            self.waits.pop(0)(None, None)

    def test_a_start_right_after_waits_for_it_and_goes_on_from_it(self):
        self.go_back()
        self.start()
        self.assertEqual((self.answers, self.claims), ([], []), "not before the save is packed")
        self.assertEqual(self.crew.status(WORLD_ID), GETTING_READY)
        self.tick()
        self.wait()
        self.assertEqual(self.answers, [(4, None, None)])
        self.assertEqual(self.claims[0]["sha256"], self.sender.latest[WORLD_ID]["sha256"])
        self.assertEqual(self.live(), MAP)

    def test_sharever_app_still_names_the_undone_save(self):
        self.go_back()
        self.sender.went_back(self.world.key)
        self.tick()
        self.start()
        self.assertEqual(self.answers, [(4, None, None)])
        self.assertEqual(self.waits, [], "nothing to wait for, and nothing fetched from a crew PC that has the undone one")
        self.assertEqual(self.live(), MAP)

    def test_it_cant_be_packed_the_files_here_stay(self):
        self.go_back()
        self.start()
        self.clock[0] += 120
        self.wait()
        self.assertEqual(self.answers, [(4, None, None)])
        self.assertEqual(self.live(), MAP)
        self.assertNotIn("pre-import", [item.reason for item in world_saves.snapshots(self.world)])

    def test_cancel_ends_the_wait(self):
        self.go_back()
        self.start()
        self.crew.cancelled.add(WORLD_ID)
        self.wait()
        self.assertEqual(self.answers, [(None, CANCELLED, "cancelled")])
        self.assertEqual((self.claims, self.live()), ([], MAP))

    def test_a_newer_save_from_another_pc_still_comes_first(self):
        self.go_back()
        self.sender.went_back(self.world.key)
        self.tick()
        self.assertIsNone(self.sender.newer_than(WORLD_ID, {**self.listed, "sha256": "f" * 64, "hostEpoch": 5}))
        self.assertIsNone(self.sender.newer_than(WORLD_ID, None))
        self.assertIsNone(self.sender.newer_than(WORLD_ID, self.sender.latest[WORLD_ID]), "it is that one")
        self.assertEqual(self.sender.newer_than(WORLD_ID, self.listed), self.sender.latest[WORLD_ID])

    def test_without_going_back_a_start_is_as_before(self):
        self.start()
        self.assertEqual(self.answers, [(4, None, None)])
        self.assertEqual(self.claims[0]["sha256"], self.listed["sha256"])
        self.assertEqual(self.live(), MAP + b"the dinos died")
        self.assertEqual(self.waits, [])

    def test_files_that_changed_by_hand_dont_count_as_newer(self):
        self.go_back()
        write(self.world, "TheIsland.ark", MAP + b"by hand")
        package = world_handoff.read_package(self.sender.paths[WORLD_ID])
        with self.unlocked(), patch.object(self.host.access, "set"):
            self.host.import_handover(self.root / "install", package, latest=True)
        self.assertEqual(self.live(), MAP + b"the dinos died")
        self.assertIn("pre-import", [item.reason for item in world_saves.snapshots(self.world)])


class PageTests(SavesTabTests):
    locals().update({n: None for n in dir(SavesTabTests) if n.startswith("test_")})

    def went(self, *later):
        now = datetime.now(timezone.utc)
        earlier = [fake(4 - n, "automatic", now - timedelta(minutes=5 + n)) for n in range(4)]   # 4, 3, 2, 1
        back = replace(fake(5, "go-back", now), back_to=(2, earlier[2].created_at))
        return [*later, back, *earlier], earlier[2]

    def rows(self, page):
        tab = page.saves_tab
        return [[w.text() for w in tab.listing.itemAt(n).widget().findChildren(QLabel) if w.text()]
                for n in range(tab.listing.count()) if tab.listing.itemAt(n).widget().findChildren(Rail)]

    def test_the_save_gone_back_to_is_on_top_and_says_you_are_here(self):
        items, good = self.went()
        page = self.tab(items)
        tab = page.saves_tab
        self.assertFalse(tab.back_card.isHidden())
        self.assertEqual(tab.back_row.title.text(), back_at(good.created_at))
        rows = self.rows(page)
        self.assertEqual(len(rows), 2, "that save and the one before it: not its copy, nor the two left behind")
        self.assertEqual(rows[0][:2], [when_words(good.created_at), HERE])
        self.assertEqual(len(page.restores), 1, "nothing to go back to where it is already")
        self.assertEqual(tab.fold.text(), "Show all 4")
        tab.fold.click()
        rows = self.rows(page)
        self.assertEqual([LEFT in row for row in rows], [True, True, False, False])
        self.assertNotIn("Newest", sum(rows, []))
        self.assertEqual(problems(page.saves), [])
        tab.fold.click()
        self.assertEqual(len(self.rows(page)), 2)

    def test_once_it_saved_again_the_note_is_gone(self):
        items, good = self.went(fake(6, "automatic", datetime.now(timezone.utc) + timedelta(minutes=5)))
        page = self.tab(items)
        self.assertTrue(page.saves_tab.back_card.isHidden())
        rows = self.rows(page)
        self.assertIn("Newest", rows[0])
        self.assertIn("You went back to this one", rows[1])
        self.assertEqual(len(page.restores), 3)

    def test_it_says_so_from_the_yes_until_it_is_done(self):
        items, good = self.went()
        page = self.tab(items[1:])
        tab = page.saves_tab
        self.hosting.busy = False

        def go_back(_key, seq):
            self.assertEqual(seq, good.seq)
            self.hosting.busy = True
            return True
        self.hosting.go_back = go_back
        with patch("sharever_connect.views.worlds.confirm", return_value=True):
            page.restores[2].click()
            settle_reads(self.app)
        self.assertEqual(tab.back_row.title.text(), f"Going back to {copy_clock(good.created_at)[0]}…")
        self.assertFalse(tab.back_card.isHidden())
        self.hosting.busy = False
        self.hosting.snapshots.return_value = items
        tab.load()
        settle_reads(self.app)
        self.assertEqual(tab.back_row.title.text(), back_at(good.created_at))

    def test_the_words(self):
        clock = datetime.now().astimezone().strftime("%H:%M")
        self.assertEqual(back_at(fake(2, "automatic", datetime.now(timezone.utc)).created_at), f"Back at {clock}")
        self.assertEqual(back_at(None), "Back at the earlier save")
        hosts = SimpleNamespace(crew=SimpleNamespace(hosts=lambda world_id: world_id == WORLD_ID))
        self.assertEqual(back_line(hosts, KEY), "The next start goes on from this save, whoever starts it.")
        for ctx, key in ((SimpleNamespace(crew=None), KEY), (hosts, "island")):
            self.assertEqual(back_line(ctx, key), "The next start goes on from this save.")


if __name__ == "__main__":
    unittest.main()
