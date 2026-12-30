"""Going back when another PC hosted the world last, in one press (29 Dec, the owner: "it should be easy, really work, and
everyone should go back when the creator does").

sharever.app lets a PC take a world over with its newest save only. So the newest one comes in first and is kept, this PC
becomes the host, and the start it is then sent begins by putting the chosen save back. Before, the button was greyed
("Start the world here once, then go back"), or, with the newer save not here yet, the choice was undone without a word."""

import json
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from sharever_connect import world_handoff, world_saves
from sharever_connect.ark_hosting import BRING_WITHIN, NOT_PUT_BACK, SAVES_TO_BRING
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.command_execution import Execution
from sharever_connect.crew_hosting import CrewHosting
from sharever_connect.preparation_io import PrepareError
from sharever_connect.replication import CHECKPOINT_SECONDS, ReplicaSender, ReplicaStore
from sharever_connect.save_reports import SaveReports
from sharever_connect.views.common import WORLDS
from sharever_connect.views.damaged_save import copy_clock
from sharever_connect.views.web_worlds import CANT_NOTE_BACK, STILL_CONNECTING
from sharever_connect.views.world_saves_tab import GO_BACK_START_TIP, HERE, RUNS_FROM, STOP_FIRST
from sharever_connect.views.worlds import (GO_BACK_LINE, GO_BACK_START, GO_BACK_START_LINE, GOES_ON, NEWER_KEPT, WorldsView,
                                           back_at, back_start, restore_backup)
from tests import test_web_start
from tests.layout_fit import problems
from tests.test_crew_checkpoints import Device, Offers
from tests.test_crew_hosting import run_now
from tests.test_damaged_save import evidence
from tests.test_go_back import KEY, MAP, WORLD_ID, Base, write
from tests.test_go_back_for_all import PageTests as BackPages
from tests.test_ui import settle_reads

DIED = MAP + b"the dinos died at the friend's"


def scope(epoch=6, world_id=WORLD_ID):
    return SimpleNamespace(world_id=world_id, epoch=epoch)


class FriendHosted(Base):
    """This PC hosted a crew world (epoch 4); then a friend's PC did (epoch 5), and its last save is the newest."""
    studio = True

    def setUp(self):
        super().setUp()
        self.clock = [0.0]
        self.good, _ = world_saves.take(self.world, "automatic")
        write(self.world, "TheIsland.ark", MAP + b"a little later")
        self.later, _ = world_saves.take(self.world, "pre-stop")
        friend = World(KEY, "TheIsland", "Crew Island", str(self.root / "friend"), has_verified_save=True, studio=True,
                       managed_epoch=5, session_name="Crew Island")
        own_world_directory(friend, allow_create=True)
        write(friend, "TheIsland.ark", DIED)
        write(friend, "76561198000000001.arkprofile", b"p" * 100)
        for _ in range(self.later.seq):   # it goes on from this PC's numbers
            write(friend, "TheIsland.ark", DIED + bytes([_ + 1]))
            world_saves.take(friend, "automatic")
        write(friend, "TheIsland.ark", DIED)
        theirs, _ = world_saves.take(friend, "pre-stop")
        self.package = world_handoff.export_package(friend, theirs, self.root / "sent-by-friend", world_id=WORLD_ID,
                                                    host_epoch=5)
        self.newest = {"sha256": self.package.sha256, "sizeBytes": self.package.size, "hostEpoch": 5,
                       "savedAt": self.package.created_at}
        self.store = ReplicaStore(self.root / "replicas")
        self.store.accept(WORLD_ID, self.package.path)
        self.offers, self.device = Offers(), Device("a")
        self.sender = ReplicaSender(self.host, self.offers, self.root / "sent", run_now, now=lambda: self.clock[0])
        self.sender.recovered, self.sender.reports = True, SaveReports(self.device)
        self.claims, self.answers, self.refuse = [], [], None
        self.social = SimpleNamespace(available=True, crew=True, claim_host=self.claim)
        self.crew = CrewHosting(self.host, self.store, lambda: self.root / "install", run_now, self.social,
                                spawn=lambda work, done: None, now=lambda: self.clock[0])
        self.crew.sender = self.sender
        self.done = []
        self.host.on_put_back = lambda key, saved: self.done.append((key, saved.seq))
        for patcher in (patch("sharever_connect.ark_hosting.server_build", return_value="1"),
                        patch.object(self.host.access, "set")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def claim(self, world_id, continue_from_last, callback, holds=None):
        self.claims.append((continue_from_last, (holds or {}).get("sha256")))
        if self.refuse:
            callback(None, "No.", self.refuse)
        else:
            callback(6, None, None)
        return True

    def start(self, back_to=None, **how):
        with self.unlocked():
            self.assertTrue(self.crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer),
                                                 latest=self.newest, back_to=back_to, **how))

    def prepare(self, epoch=6):
        """What the start sharever.app sends does first."""
        with self.unlocked():
            self.host.bring_expected(self.root / "install", scope(epoch))
            return self.host.put_back_expected(scope(epoch))

    def live(self):
        return (self.world.directory / "TheIsland.ark").read_bytes()

    def reasons(self):
        return [item.reason for item in self.snapshots()]


class OnePress(FriendHosted):
    def test_the_newest_save_comes_in_and_is_kept_then_the_world_starts_from_the_chosen_one(self):
        self.start(self.good.seq)
        self.assertEqual(self.answers, [(6, None, None)])
        self.assertEqual(self.claims, [(False, self.newest["sha256"])], "sharever.app is told of the newest save")
        self.assertEqual(self.live(), DIED, "nothing is put back before this PC is the host")
        self.assertEqual(self.host.expected_back(WORLD_ID)["seq"], self.good.seq)
        self.assertTrue(self.prepare())
        self.assertEqual(self.live(), MAP)
        self.assertEqual(self.done, [(KEY, self.good.seq)])
        self.assertIsNone(self.host.expected_back(WORLD_ID))
        self.assertIsNone(self.host.worlds[KEY].managed_epoch, "the start here sets the new one")
        newest = self.snapshots()[-1]
        self.assertEqual((newest.reason, newest.back_to), ("go-back", (self.good.seq, self.good.created_at)))
        kept = [item for item in self.snapshots() if any(size == len(DIED) for name, size, *_ in item.files
                                                         if name.endswith("TheIsland.ark"))]
        self.assertTrue(kept, "the friend's save can be gone back to as well")

    def test_the_next_steps_of_the_same_start_change_nothing_more(self):
        self.start(self.good.seq)
        self.prepare()
        count = len(self.snapshots())
        for _ in range(2):   # world.applyConfig, world.start
            self.assertFalse(self.prepare())
        self.assertEqual((self.live(), len(self.snapshots())), (MAP, count))

    def test_a_no_from_sharever_app_leaves_no_choice_behind(self):
        self.refuse = "running_elsewhere"
        self.start(self.good.seq)
        self.assertEqual(self.answers[0][2], "running_elsewhere")
        self.assertIsNone(self.host.expected_back(WORLD_ID))
        self.assertEqual(world_saves._SPARED, {})
        self.refuse = None
        self.start()
        self.assertFalse(self.prepare(), "a later Start goes on from the newest save")
        self.assertEqual(self.live(), DIED)

    def test_an_answer_that_was_lost_may_have_been_a_yes(self):
        self.refuse = "offline"
        with patch("sharever_connect.social_qt.TRANSIENT", {"offline"}):
            self.start(self.good.seq)
        self.assertEqual(self.host.expected_back(WORLD_ID)["seq"], self.good.seq)
        self.assertTrue(self.prepare(), "its start came")
        self.assertEqual(self.live(), MAP)

    def test_another_start_pressed_since_never_goes_back(self):
        self.start(self.good.seq)
        undo = self.crew.start_asked(WORLD_ID)
        self.assertIsNone(self.host.expected_back(WORLD_ID))
        undo()
        self.assertEqual(self.host.expected_back(WORLD_ID)["seq"], self.good.seq, "refused: the earlier one may still come")
        self.start()
        self.assertFalse(self.prepare())
        self.assertEqual(self.live(), DIED)

    def test_the_host_already_asks_the_usual_way(self):
        asked = []

        def ask():
            undo = self.crew.start_asked(WORLD_ID)
            asked.append(self.host.expected_back(WORLD_ID)["seq"])
            return undo
        undo = self.crew.request_back(WORLD_ID, self.good.seq, ask)
        self.assertEqual(asked, [self.good.seq])
        self.assertIsNone(self.crew.asking_back)
        undo()
        self.assertIsNone(self.host.expected_back(WORLD_ID), "a clear no ends it")

    def test_the_choice_cant_be_noted_nothing_is_claimed(self):
        with patch.object(self.host, "_write_notes", side_effect=OSError("full")):
            self.start(self.good.seq)
        self.assertEqual((self.claims, self.answers[0][2]), ([], "copy"))

    def test_the_chosen_save_isnt_cleaned_away_meanwhile(self):
        with patch("sharever_connect.world_saves.keep", side_effect=lambda items, *_: {items[-1].seq}):
            self.start(self.good.seq)
            self.assertIn(self.good.seq, [item.seq for item in self.snapshots()])
            self.assertTrue(self.prepare())
        self.assertEqual(self.live(), MAP)
        self.assertEqual(world_saves._SPARED, {}, "as usual again")

    def test_after_a_restart_of_connect_it_still_goes_back(self):
        self.start(self.good.seq)
        world_saves._SPARED.clear()
        self.assertTrue(self.prepare())
        self.assertEqual(self.live(), MAP)

    def test_a_save_that_cant_be_put_back_stops_the_start(self):
        for spoil in ("gone", "late", "broken"):
            with self.subTest(spoil):
                self.start(self.good.seq)
                if spoil == "late":
                    path = self.root / SAVES_TO_BRING
                    notes = json.loads(path.read_text(encoding="utf-8"))
                    with patch("sharever_connect.ark_hosting.time.time", return_value=time.time() + BRING_WITHIN + 1):
                        with self.assertRaisesRegex(PrepareError, NOT_PUT_BACK[:30]):
                            self.prepare()
                    self.assertTrue(notes)
                elif spoil == "gone":
                    self.host.expect_back(WORLD_ID, 9999)
                    with self.assertRaises(PrepareError):
                        self.prepare()
                else:
                    with patch("sharever_connect.world_saves.restore", side_effect=PrepareError("Disk full.")):
                        with self.assertRaisesRegex(PrepareError, "Disk full"):
                            self.prepare()
                self.assertEqual(self.live(), DIED, "never half, and not said to be done")
                self.assertEqual(self.done, [])
                self.assertIsNone(self.host.expected_back(WORLD_ID))

    def test_no_pc_has_the_newest_save_any_more(self):
        """The owner goes on without it, from the last one here, then back to the chosen one."""
        self.store = ReplicaStore(self.root / "none")
        self.crew.store = self.store
        self.start(self.good.seq, continue_from_last=True)
        self.assertEqual(self.answers, [(6, None, None)])
        self.assertTrue(self.claims[0][0])
        self.assertTrue(self.prepare())
        self.assertEqual(self.live(), MAP)

    def test_a_package_never_goes_over_the_save_that_was_put_back(self):
        """The start can come before the older save was brought in (place): it did both by then."""
        steps = []
        self.crew.submit = lambda work, done: steps.append((work, done)) or True
        with patch.object(self.crew, "older_copy", return_value={
                "path": self.store.newest(WORLD_ID)["path"], "sha256": self.package.sha256, "size": self.package.size}):
            self.crew.known[WORLD_ID] = {"latest": {"sha256": "f" * 64}}
            with self.unlocked():
                self.crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), continue_from_last=True,
                                     latest={"sha256": "f" * 64}, back_to=self.good.seq)
                run_now(*steps.pop(0))   # checked, claimed
        self.assertTrue(self.prepare())
        self.assertEqual(self.live(), MAP)
        with self.unlocked():
            run_now(*steps.pop(0))
        self.assertEqual(self.live(), MAP)
        self.assertEqual(self.answers, [(6, None, None)])

    def test_the_crew_gets_it_as_soon_as_the_world_runs(self):
        self.sender.checkpoints = lambda: True
        self.start(self.good.seq)
        self.prepare()
        self.host.worlds[KEY] = replace(self.host.worlds[KEY], managed_epoch=6)
        self.host.run = SimpleNamespace(world=KEY)
        self.sender.tick(evidence(True, "PLAYING"))
        self.assertEqual([item[0] for item in self.offers.offered], [self.snapshots()[-1].seq])
        for _ in range(5):
            self.clock[0] += 60
            self.sender.tick(evidence(True, "PLAYING"))
        self.assertEqual(len(self.offers.offered), 1, "then every half hour, as always")

    def test_a_world_that_didnt_go_back_waits_its_half_hour(self):
        self.sender.checkpoints = lambda: True
        self.host.run = SimpleNamespace(world=KEY)
        self.sender.tick(evidence(True, "PLAYING"))
        self.assertEqual(self.offers.offered, [])
        self.clock[0] += CHECKPOINT_SECONDS + 1
        self.sender.tick(evidence(True, "PLAYING"))
        self.assertEqual(len(self.offers.offered), 1)


class CommandTests(unittest.TestCase):
    def test_the_start_goes_back_before_anything_else(self):
        """After the newest save came in, before the settings are checked against the files."""
        for kind in ("world.prepare", "world.applyConfig", "world.start"):
            order = []
            host = MagicMock(storage_available=True)
            host._superseded.return_value = host.web_deleted.return_value = False
            host.bring_expected.side_effect = lambda *_: order.append("bring")
            host.put_back_expected.side_effect = lambda *_: order.append("back")
            host._need_idle.side_effect = lambda: order.append("work") or (_ for _ in ()).throw(PrepareError("stop"))
            host.run = None
            execution = Execution.__new__(Execution)
            execution.host, execution.root = host, self
            lease = MagicMock()
            lease.progress.side_effect = lambda *_: None
            claim = SimpleNamespace(kind=kind, scope=Mock(world_id=WORLD_ID), world_name="x")
            with self.assertRaises(PrepareError):
                execution._perform(claim, MagicMock(), lease, allow_install=False)
            self.assertEqual(order, ["bring", "back", "work"], kind)


class WhoHostedLast(unittest.TestCase):
    def test_back_start(self):
        def asked(summary, studio=True):
            summary = summary and {"worldId": WORLD_ID, **summary}
            view = SimpleNamespace(web=SimpleNamespace(worlds=[summary] if summary else []))
            views = {WORLDS: view}
            return back_start(SimpleNamespace(window=SimpleNamespace(views=views)), SimpleNamespace(key=KEY, studio=studio))
        self.assertIsNotNone(asked({"status": "stopped", "hostDeviceId": "pc-2", "hostIsThisDevice": False}))
        self.assertIsNotNone(asked({"status": "stopped", "hostDeviceId": None}), "a host PC that was removed")
        self.assertIsNone(asked({"status": "stopped", "hostDeviceId": "me", "hostIsThisDevice": True}))
        self.assertIsNone(asked({"status": "not_started"}), "nobody has a save of it")
        self.assertIsNone(asked(None))
        self.assertIsNone(asked({"status": "stopped"}, studio=False))
        self.assertIsNone(back_start(SimpleNamespace(window=None), SimpleNamespace(key=KEY, studio=True)))


class QuestionTests(BackPages):
    locals().update({n: None for n in dir(BackPages) if n.startswith("test_")})

    ELSEWHERE = {"worldId": WORLD_ID, "status": "stopped", "hostDeviceId": "pc-2", "hostIsThisDevice": False,
                 "hostOnline": False, "role": "owner", "name": "The Island"}

    def elsewhere(self, plan=("here", ""), **changes):
        summary = {**self.ELSEWHERE, **changes}
        for target, answer in (("worlds.back_start", summary), ("web_worlds.start_plan", plan)):
            patcher = patch(f"sharever_connect.views.{target}", return_value=answer)
            patcher.start()
            self.addCleanup(patcher.stop)
        return summary

    def test_one_press_asks_and_starts_from_that_save(self):
        summary = self.elsewhere()
        items, good = self.went()
        page = self.tab(items[1:])
        self.assertTrue(all(button.isEnabled() for button in page.restores))
        self.assertIn(GO_BACK_START_TIP, page.restores[0].toolTip())
        self.assertNotIn("Newest", self.texts(page), "the newest one is with the other PC")
        web = page.ctx.window.views[WORLDS].web
        self.hosting.go_back = Mock()
        with (patch.object(web, "start") as start,
              patch("sharever_connect.views.worlds.confirm", return_value=True) as asked):
            page.restores[2].click()
            settle_reads(self.app)
        title, text, yes = asked.call_args[0][1:4]
        self.assertEqual((title, yes), (f"Go back to {copy_clock(good.created_at)[0]}?", GO_BACK_START))
        self.assertEqual(text, f"{GO_BACK_START_LINE} {NEWER_KEPT}")
        start.assert_called_once_with({**summary, "backTo": {"seq": good.seq, "createdAt": good.created_at}})
        self.hosting.go_back.assert_not_called()
        self.assertTrue(page.saves_tab.back_card.isHidden(), "nothing is said before it starts")

    def test_a_newest_save_no_pc_has_isnt_said_to_be_kept(self):
        self.elsewhere()
        page = self.tab(self.saves(3))
        page.ctx.crew = MagicMock(known={WORLD_ID: {"latest": {"sha256": "b" * 64, "held": False}}})
        web = page.ctx.window.views[WORLDS].web
        with patch.object(web, "start"), patch("sharever_connect.views.worlds.confirm", return_value=False) as asked:
            page.ctx.crew.lost.return_value = True
            restore_backup(None, page.ctx, page.saves_tab.world, 1)
            settle_reads(self.app)
        self.assertEqual(asked.call_args[0][2], GO_BACK_START_LINE)

    def test_a_no_starts_nothing(self):
        self.elsewhere()
        page = self.tab(self.saves(3))
        web = page.ctx.window.views[WORLDS].web
        with patch.object(web, "start") as start, patch("sharever_connect.views.worlds.confirm", return_value=False):
            page.restores[1].click()
            settle_reads(self.app)
        start.assert_not_called()

    def test_this_pc_hosted_it_last_the_question_is_the_short_one(self):
        page = self.tab(self.saves(3))
        self.hosting.go_back = Mock(return_value=True)
        with patch("sharever_connect.views.worlds.confirm", return_value=True) as asked:
            page.restores[1].click()
            settle_reads(self.app)
        self.assertEqual(asked.call_args[0][2:4], (GO_BACK_LINE, "Go back"))
        self.hosting.go_back.assert_called_once()

    def test_a_save_put_back_here_before_the_friend_hosted_says_nothing(self):
        self.elsewhere()
        items, good = self.went()
        page = self.tab(items)
        self.assertTrue(page.saves_tab.back_card.isHidden())
        self.assertNotIn(HERE, self.texts(page))
        self.assertEqual(len(page.restores), 2, "that one can be gone back to again")

    def test_why_it_cant_be_done_now(self):
        for plan, why in ((("here", "Download the ARK server files first."), "Download the ARK server files first."),
                          ((None, ""), STOP_FIRST)):
            self.elsewhere(plan)
            page = self.tab(self.saves(3))
            self.assertFalse(any(button.isEnabled() for button in page.restores))
            self.assertEqual(page.saves_tab.note.text(), why)

    def test_it_says_so_while_it_starts_and_once_it_runs(self):
        items, good = self.went()
        page = self.tab(items[1:])
        tab = page.saves_tab
        view = page.worlds_view()
        tab.world_id = lambda: WORLD_ID
        view.web.backs[WORLD_ID] = {"seq": good.seq, "createdAt": good.created_at}
        with patch.object(view, "starting_key", return_value="island"):
            tab.follow()
            settle_reads(self.app)
            self.assertEqual(tab.back_row.title.text(), f"Going back to {copy_clock(good.created_at)[0]}…")
            self.assertFalse(tab.back_card.isHidden())
            self.assertEqual(problems(page.saves), [])
            view.web.backs.clear()
            self.hosting.snapshots.return_value = items
            with patch("sharever_connect.views.worlds.backups_running", return_value=True):
                tab.follow()
                settle_reads(self.app)
                self.assertEqual(tab.back_row.title.text(), back_at(good.created_at))
                self.assertIn(RUNS_FROM, self.texts(page))
                self.assertEqual(page.restores, [])

    def test_the_start_says_when_it_went_back(self):
        view = SimpleNamespace(web=SimpleNamespace(backs={WORLD_ID: {"seq": 2}}), ctx=SimpleNamespace(toast=Mock()),
                               refresh=Mock())
        WorldsView.started_back(view, KEY, SimpleNamespace(created_at="2026-12-29T01:00:00Z"))
        self.assertEqual(view.ctx.toast.call_args[0], (back_at("2026-12-29T01:00:00Z"), GOES_ON, "success"))
        self.assertEqual(view.web.backs, {})


class StartTests(test_web_start.StartTests):
    locals().update({n: None for n in dir(test_web_start.StartTests) if n.startswith("test_")})
    BACK = {"seq": 7, "createdAt": "2026-12-29T01:00:00Z"}

    def listed(self, **changes):
        view, card = self.card({**test_web_start.FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "owner",
                                "crewName": "Crew", **changes})
        self.crew(card)
        self.asked, self.reply = [], [None]

        def start_here(world_id, done, continue_from_last=False, need_copy=True, latest=None, back_to=None):
            self.asked.append((continue_from_last, back_to))
            answer = self.reply.pop(0) if self.reply else None
            done(*(answer or (7, None, None)))
            return True
        card.ctx.crew.start_here = start_here
        card.ctx.crew.lost.return_value = False
        return card

    def go(self, card, world=None):
        card.start({**(world or card.worlds[0]), "backTo": self.BACK})
        self.settle(self.model)

    def test_the_crews_way_gets_the_save_to_go_back_to(self):
        card = self.listed()
        self.go(card)
        self.assertEqual(self.asked, [(False, 7)])
        self.assertEqual(card.backs, {test_web_start.WORLD.lower(): self.BACK})
        card.start(card.worlds[0])   # another Start is an ordinary one
        self.settle(self.model)
        self.assertEqual(self.asked[1:], [(False, None)])
        self.assertEqual(card.backs, {})

    def test_try_again_after_a_failure_still_goes_back(self):
        card = self.listed()
        self.reply = [(None, "It didn’t work.", "copy")]
        self.go(card)
        self.assertEqual(card.backs, {})
        card.start(card.start_failure["world"])
        self.settle(self.model)
        self.assertEqual(self.asked, [(False, 7), (False, 7)])

    def test_waiting_for_a_pc_that_is_off_keeps_the_choice(self):
        card = self.listed()
        card.ctx.crew.copy_for.return_value, card.ctx.crew.known = None, {}
        self.reply = [(None, "It is on Anna’s PC.", "needs_latest_save")]
        self.go(card)
        self.assertEqual(card.awaiting[test_web_start.WORLD.lower()]["backTo"], self.BACK)
        card.awaiting[test_web_start.WORLD.lower()]["auto"] = True
        card.ctx.crew.known = {test_web_start.WORLD.lower(): {"latest": {"sha256": "a" * 64}}}
        card.ctx.crew.has_save.return_value = True
        card.check_awaiting()
        self.settle(self.model)
        self.assertEqual(self.asked, [(False, 7), (False, 7)])

    def test_the_newest_save_is_nowhere_it_goes_on_without_asking_again(self):
        card = self.listed()
        latest = {"sha256": "b" * 64, "held": False}
        with (patch.object(card, "lost", return_value=True), patch("sharever_connect.views.web_worlds.newest_save",
                                                                   return_value=latest),
              patch("sharever_connect.views.web_worlds.confirm") as asked):
            self.go(card)
            self.settle(self.model)
        asked.assert_not_called()
        self.assertEqual(self.asked, [(True, 7)])

    def test_this_pc_became_the_host_with_the_first_try(self):
        card = self.listed(hostDeviceId="me", hostIsThisDevice=True)
        card.ctx.crew.request_back.side_effect = lambda world_id, seq, ask: self.asked.append(seq) or ask()
        self.go(card)
        self.assertEqual((self.asked, len(self.calls("request_world"))), ([7], 1))
        card.starting.clear()
        card.ctx.crew.request_back.side_effect = OSError("full")
        self.go(card)
        self.assertEqual(len(self.calls("request_world")), 1, "never from the save the player leaves")
        self.assertEqual(self.toasts[-1][1], CANT_NOTE_BACK)

    def test_not_connected_yet_nothing_starts(self):
        card = self.listed()
        card.ctx.crew.available = False
        with patch("sharever_connect.views.web_worlds.start_plan", return_value=("here", "")):
            self.go(card)
        self.assertEqual((self.asked, self.calls("claim_host")), ([], []))
        self.assertEqual(self.toasts[-1][1], STILL_CONNECTING)


if __name__ == "__main__":
    unittest.main()
