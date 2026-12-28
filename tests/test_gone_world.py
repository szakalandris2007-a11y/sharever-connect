"""0.5.3: a world that was deleted, or that this account isn't in any more, is gone everywhere. Nothing asks
sharever.app about it, and nothing on screen points to it. One rule decides it (SocialModel.gone_world): the last whole
worlds/list doesn't name it. A list with a world left out, an error, no list, another account and being signed out never
say that, a world that comes back works as before, and no save on this PC is touched."""

import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QObject

from sharever_connect import save_guard, social
from sharever_connect.device_session import Connection, ConnectionState
from sharever_connect.social import SocialError, WorldList
from sharever_connect.social_qt import LIST_FULL, SocialModel
from sharever_connect.views.mods_page import ModsModel
from tests import test_parity, test_social
from tests.test_b27_leave_real import ANNA, Base

ONE = "313dd61d-1683-4022-a691-4919f2d121f2"
TWO = "413dd61d-1683-4022-a691-4919f2d121f2"
NAMES = {ONE: "Zzone", TWO: "Zztwo"}


def listed(*world_ids, whole=True):
    reply = WorldList(worlds=[{"worldId": world_id, "name": NAMES.get(world_id, "World")} for world_id in world_ids])
    reply.whole = whole
    return reply


class Case(test_social.QtCase):
    """The real SocialModel; sharever.app is a client with canned answers that records what it is asked."""

    def setUp(self):
        self.site = test_social.FakeClient()
        self.site.claim_host = lambda *args, **more: self.site._call("claim_host", *args)
        self.site.answers = {"worlds/get": {}, "worlds/snapshots": {"snapshots": []}, "worlds/leave": {"ok": True},
                             "worlds/delete": {"ok": True}, "worlds/list": listed(ONE, TWO)}
        self.at = 100.0
        self.session = NS(connection=Connection(ConnectionState.CONNECTED, "Linked."), site_minor=13, device_id="pc-1")
        self.model = SocialModel(self.site, self.session, now=lambda: self.at)
        self.addCleanup(self.model.close)

    def call(self, path, body=None):
        """(reply, error code) of one call."""
        got = []
        self.assertTrue(self.model.call(path, body or {}, lambda reply, error, code: got.append((reply, code))))
        self.settle(self.model)
        return got[0]

    def read(self, answer):
        self.at += 10
        self.site.answers["worlds/list"] = answer
        return self.call("worlds/list")

    def lose(self, world_id=ONE):
        """The account had both worlds; the next list doesn't name ``world_id`` any more."""
        self.read(listed(ONE, TWO))
        self.read(listed(*({ONE, TWO} - {world_id})))
        self.site.calls.clear()


class Rule(Case):
    def test_a_world_the_whole_list_no_longer_names_is_not_asked_about(self):
        self.lose()
        self.assertTrue(self.model.gone_world(ONE.upper()))
        self.assertFalse(self.model.gone_world(TWO))
        for path in ("worlds/get", "worlds/snapshots"):
            self.assertEqual(self.call(path, {"worldId": ONE}), (None, "not_found"))
        self.assertEqual(self.site.calls, [])
        self.assertIsNone(self.call("worlds/get", {"worldId": TWO})[1])
        self.assertEqual(len(self.site.calls), 1)

    def test_no_other_way_asks_about_it_either(self):
        self.lose()
        said = []
        note = lambda *answer: said.append(answer)   # noqa: E731
        self.model.request_world(ONE, "start", note)
        self.model.request_world_code(ONE, "stop", note)
        self.model.claim_host(ONE, False, note)
        self.model.members(ONE, note)
        self.model.invite(ONE, [test_social.ALEX], note)
        self.settle(self.model)
        self.assertEqual(self.site.calls, [])
        self.assertEqual(len(said), 5)
        self.assertTrue(all(answer[1] for answer in said), "each of them says why")

    def test_a_call_that_waited_behind_the_list_is_not_sent(self):
        self.read(listed(ONE, TWO))
        self.at += 10
        self.site.answers["worlds/list"] = listed(TWO)
        codes = []
        self.model.call("worlds/list", {}, lambda *_: self.model.call(
            "worlds/get", {"worldId": ONE}, lambda _reply, _error, code: codes.append(code)))
        self.settle(self.model)
        self.assertEqual(codes, ["not_found"], "the list's own callback knows it already")

    def test_a_list_with_a_world_left_out_says_nothing(self):
        self.read(listed(ONE, TWO))
        self.read(listed(TWO, whole=False))
        self.assertFalse(self.model.worlds_whole)
        self.assertFalse(self.model.gone_world(ONE))
        self.assertIsNone(self.call("worlds/get", {"worldId": ONE})[1])
        others = [str(uuid.uuid4()) for _ in range(LIST_FULL)]
        self.read(listed(*others))   # as many as an answer holds: there may be more
        self.assertFalse(self.model.gone_world(ONE))
        self.read({"worlds": []})    # not said to be whole
        self.assertFalse(self.model.gone_world(ONE))

    def test_an_error_says_nothing(self):
        self.read(listed(ONE, TWO))
        for error in (SocialError("network"), SocialError("server_error", 500), SocialError("not_found", 404)):
            self.read(error)
            self.assertFalse(self.model.gone_world(ONE), error.code)

    def test_signed_out_or_another_account_says_nothing(self):
        self.lose()
        self.session.device_id = None
        self.assertFalse(self.model.gone_world(ONE))
        self.session.device_id = "pc-2"
        self.assertFalse(self.model.gone_world(ONE))
        self.read(listed(TWO))   # the other account never had it
        self.assertFalse(self.model.gone_world(ONE))
        self.assertIsNone(self.call("worlds/get", {"worldId": ONE})[1])

    def test_a_list_asked_for_by_the_account_before_says_nothing(self):
        self.read(listed(ONE, TWO))
        self.site.answers["worlds/list"] = listed(TWO)
        self.model.call("worlds/list", {}, lambda *_: None)
        self.session.device_id = "pc-2"   # signed in as someone else while the answer was on its way
        self.settle(self.model)
        self.session.device_id = "pc-1"
        self.assertFalse(self.model.gone_world(ONE))

    def test_a_world_the_list_never_named_is_asked_about(self):
        self.read(listed(TWO))   # made or joined since: the next list has it
        self.assertFalse(self.model.gone_world(ONE))
        self.assertIsNone(self.call("worlds/get", {"worldId": ONE})[1])

    def test_a_world_that_comes_back_works_again(self):
        for back in (listed(ONE, TWO), listed(ONE, whole=False)):
            with self.subTest(whole=back.whole):
                self.lose()
                self.read(back)
                self.assertFalse(self.model.gone_world(ONE))
                self.assertIsNone(self.call("worlds/get", {"worldId": ONE})[1])

    def test_a_world_the_heartbeat_said_is_deleted_is_gone_also_after_a_restart(self):
        self.model.deleted_world = lambda world_id: world_id == ONE
        self.assertTrue(self.model.gone_world(ONE), "no list yet")
        self.assertFalse(self.model.gone_world(TWO))
        self.assertEqual(self.call("worlds/snapshots", {"worldId": ONE})[1], "not_found")
        self.assertEqual(self.site.calls, [])

    def test_what_the_player_chose_still_goes_out(self):
        self.lose()
        for path in ("worlds/leave", "worlds/delete"):
            self.assertIsNone(self.call(path, {"worldId": ONE})[1])
        self.assertEqual([call[1] for call in self.site.calls], ["worlds/leave", "worlds/delete"])

    def test_the_real_client_says_whether_the_list_was_whole(self):
        good = test_parity.CASES["worlds/list"][1]
        client, _ = test_social.client({"worlds/list": good})
        self.assertIs(client.parity("worlds/list").whole, True)
        client, _ = test_social.client({"worlds/list": {"worlds": [*good["worlds"], {"worldId": "nope"}]}})
        with patch.object(social, "drop_unreadable", side_effect=social.drop_unreadable) as dropped:
            answer = client.parity("worlds/list")
        dropped.assert_called()
        self.assertIs(answer.whole, False)
        self.assertEqual(len(answer["worlds"]), 1)


class Pages(Case):
    def test_the_save_decision_doesnt_ask_who_has_it(self):
        crew = NS(social=self.model, log=None)
        self.lose()
        self.assertIsNone(save_guard._rows(crew, ONE, "now"))
        self.assertEqual(self.site.calls, [])
        self.assertEqual(save_guard._rows(crew, TWO, "now"), [])
        self.assertEqual(len(self.site.calls), 1)

    def test_a_mod_list_isnt_used_in_a_world_that_is_gone(self):
        link = NS(modlist_id="list-1", revision=2, sync="follow")
        mods = ModsModel(NS(social=self.model, client_mods=NS(names=dict(NAMES), sync=NS(
            hosts={ONE: NS(link=link), TWO: NS(link=link)}))), worlds=lambda: [])
        self.read(listed(ONE, TWO))
        self.assertEqual({use[0] for use in mods.worlds_using("list-1")}, {ONE, TWO})
        self.lose()
        self.assertEqual({use[0] for use in mods.worlds_using("list-1")}, {TWO})


class Offer(Base):
    """A stopped world's last save, kept ready on this PC (ReplicaSender.seeds): the worlds/snapshots of 0.5.2 were
    asked for these, every two minutes, also for a world that was gone."""

    def setUp(self):
        super().setUp()
        self.packed_world()
        self.assertIn(ONE, self.sender.seeds)
        self.package = self.sender.paths[ONE]
        self.names = None      # what the list names; None: not known
        self.read_at = time.monotonic() + 1000   # read after the save was made
        self.sender.listed = self.look

    def look(self, world_id, since=None):
        if self.names is None or since is not None and self.read_at <= since and world_id not in self.names:
            return None
        return world_id in self.names

    def test_a_world_that_isnt_listed_any_more_is_not_offered(self):
        self.names = {ONE}
        self.sender.seed_tick()
        self.assertIn(ONE, self.sender.seeds)
        self.names = {TWO}
        self.sender.seed_tick()
        self.assertEqual(self.sender.seeds, {})
        self.assertTrue(self.package.is_file(), "its save stays on this PC")
        self.assertIn(ONE, self.sender.latest)

    def test_also_while_another_step_runs_or_without_the_network(self):
        for part, value in (("busy", True), ("transport", None)):
            with self.subTest(part):
                self.names = {ONE}
                self.sender.seed_tick()
                self.assertIn(ONE, self.sender.seeds)
                self.names = set()
                with patch.object(self.sender, part, value):
                    self.sender.seed_tick()
                    self.assertEqual(self.sender.seeds, {})

    def test_a_deleted_world_is_dropped_at_once_too(self):
        self.engine.web_deleted = lambda world_id: True
        self.sender.busy = True
        self.sender.seed_tick()
        self.assertEqual(self.sender.seeds, {})

    def test_a_deleted_or_left_world_leaves_its_network_at_once_a_taken_over_one_lingers(self):
        """28 Dec, 0.5.9: the session stayed 5 minutes after a delete, and sharever.app refused this PC in it."""
        moves = []
        self.sender.transport.leave_world = lambda world_id: moves.append(("leave", world_id))
        self.sender.transport.close_world = lambda world_id: moves.append(("close", world_id))

        def go(expected, **changes):
            moves.clear()
            self.names = {ONE}
            self.sender.seed_tick()
            self.sender._seed_packed(ONE)
            self.sender.seeds[ONE].opened = True
            for name, value in changes.items():
                setattr(self, name, value) if name == "names" else setattr(self.engine, name, value)
            self.sender.seed_tick()
            self.assertEqual(self.sender.seeds, {})
            self.assertEqual(moves, [(expected, ONE)])

        self.sender.latest[ONE]["hostEpoch"] = 1
        kept = self.engine.web_deleted
        go("leave", web_deleted=lambda world_id: True)
        self.engine.web_deleted = kept
        go("leave", names={TWO})
        go("close", _epoch_retired=lambda world_id, epoch: True)

    def test_deleted_for_good_leaves_nothing_of_it_here(self):
        """Delete forever (save_tools.forget_saves): not offered, not known as this PC's save, not waited for."""
        self.sender.seed_tick()
        self.sender.finals[ONE] = True
        self.sender.forget(ONE.upper())
        for known in (self.sender.seeds, self.sender.latest, self.sender.paths, self.sender.packed, self.sender.finals):
            self.assertNotIn(ONE, known)
        self.sender.seed_tick()
        self.assertEqual(self.sender.seeds, {})

    def test_not_known_or_a_list_older_than_the_save_drops_nothing(self):
        self.sender.seed_tick()
        self.assertIn(ONE, self.sender.seeds)
        self.names, self.read_at = {TWO}, 0.0   # a world made since the list was read, played and stopped here
        self.sender.seed_tick()
        self.assertIn(ONE, self.sender.seeds)

    def test_a_world_that_comes_back_is_offered_again(self):
        self.names = {TWO}
        self.sender.seed_tick()
        self.names = None   # signed out
        self.sender.seed_tick()
        self.assertEqual(self.sender.seeds, {})
        self.names = {ONE, TWO}
        self.sender.seed_tick()
        self.assertEqual(self.sender.seeds[ONE].path, self.package)

    def test_the_seeds_a_restart_brings_back_go_as_well(self):
        self.start_connect()
        self.sender.listed = self.look
        self.sender.tick(self.stopped)
        self.assertIn(ONE, self.sender.seeds)
        self.names = {TWO}
        self.sender.seed_tick()
        self.assertEqual(self.sender.seeds, {})


class Wiring(Case):
    """CommandJobs joins the parts."""

    def setUp(self):
        super().setUp()
        from sharever_connect.command_qt import CommandJobs
        window = QObject()
        window.ctx = NS(social=self.model, toast=MagicMock())
        self.window = window
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.engine.web_deleted = lambda world_id: world_id == TWO
        hosting.web_progress, hosting.web_notice = None, ""
        device = MagicMock()
        device.device_id = "pc-1"
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands-v2.sqlite3"
        self.jobs = CommandJobs(path, device, hosting, MagicMock(), window)
        self.addCleanup(self.jobs.close)
        if self.jobs.worker is None:
            self.skipTest("Windows only")
        self.jobs.timer.stop()

    def test_the_list_and_the_heartbeat_reach_the_saves_kept_ready(self):
        self.assertTrue(self.model.gone_world(TWO), "deleted, says the heartbeat")
        self.lose()
        self.assertIs(self.jobs.replication.listed(ONE), False)
        self.assertIs(self.jobs.replication.listed(TWO), True)
        self.assertIsNone(self.jobs.replication.listed(ONE, self.at + 1), "the list is older than the save")

    def test_deleting_a_world_everywhere_reaches_every_page_and_the_engine(self):
        """0.5.4: CommandJobs drives deleting.Deletions, and a world that is gone leaves the pages at once."""
        self.assertIs(self.window.ctx.deleting, self.jobs.deleting)
        marked, forgot = [], []
        self.jobs.hosting.engine.mark_web_deleted = lambda worlds: marked.extend(worlds) or True
        self.jobs._views = lambda: [NS(web=NS(forget=forgot.append)), NS()]
        self.jobs._world_deleted(ONE)
        self.assertEqual((marked, forgot), ([ONE], [ONE]))
        with patch.object(self.jobs.deleting, "tick") as tick:
            self.jobs.ticks = 3   # the two-second round comes with the next one
            self.jobs.tick()
        self.assertTrue(tick.called)
        self.jobs.close()
        self.assertTrue(self.jobs.deleting.closed)

    def test_a_step_of_a_delete_is_a_hosting_step(self):
        done = []
        self.jobs.hosting.active.return_value = None   # not known yet
        self.assertFalse(self.jobs._delete_job(lambda: 1, lambda *answer: done.append(answer)))
        self.jobs.hosting.active.return_value = False
        self.jobs.hosting.submit.side_effect = lambda work, action: (work(), True)[1]
        self.assertTrue(self.jobs._delete_job(lambda: 1, lambda *answer: done.append(answer)))
        self.jobs._delete_job(lambda: 1 / 0, lambda *answer: done.append(answer))
        self.assertEqual(done, [], "said on the UI thread, in its own turn")
        QCoreApplication.instance().processEvents()
        self.assertEqual((done[0], type(done[1][1])), ((1, None), ZeroDivisionError))

    def test_a_leave_that_waits_for_its_save_goes_on(self):
        self.lose()
        self.jobs.leaving.add("world", ONE, "Zzone", "Bence", [(ONE, "Zzone")])
        self.assertIsNone(self.jobs.replication.listed(ONE), "its save stays on offer")
        self.jobs.leaving.cancel(next(iter(self.jobs.leaving.entries)))
        self.assertIs(self.jobs.replication.listed(ONE), False)


class WorldsPage(Case):
    """What Worlds keeps about a world outside its list: the start that failed or was refused, Get ready to host."""

    def page(self, **web):
        web = NS(**{"social": self.model, "worlds": [], "blocked": None, "start_failure": None, "asked_here": tuple,
                    "loading": False, "loaded_at": 1.0, "error": "", **web})
        ctx = NS(social=self.model, hosting=NS(start_failure=None))
        return NS(web=web, ctx=ctx, start_step=lambda: None)

    def test_a_failed_start_of_a_world_that_is_gone_goes(self):
        from sharever_connect.views.worlds import WorldsView
        for who in ("web", "hosting"):
            page = self.page()
            holder = page.web if who == "web" else page.ctx.hosting
            holder.start_failure = {"worldId": ONE, "world": {"worldId": ONE}, "name": "Zzone", "step": 0, "at": 1.0}
            self.read(listed(ONE, TWO))
            with self.subTest(who):
                page.web.worlds = [{"worldId": ONE, "status": "stopped"}]
                self.assertIsNotNone(WorldsView.failed_start(page, None))
                self.read(listed())   # it was the only one, so the page's list is empty
                page.web.worlds = []
                self.assertIsNone(WorldsView.failed_start(page, None))
                self.assertIsNone(holder.start_failure)

    def test_get_ready_says_nothing_about_a_world_that_isnt_listed(self):
        from sharever_connect.views.worlds import WorldsView
        page = self.page()
        state = {"state": "failed", "step": 0, "reason": "", "name": "Zzone"}
        page.ready_host = NS(working=lambda: None, states={ONE: state}, state=lambda world_id: state, dismiss=None)
        page.ready_steps = MagicMock(failed=False)
        self.read(listed(ONE, TWO))
        WorldsView.refresh_ready(page)
        page.ready_steps.fail.assert_called_once()
        page.ready_steps.reset_mock()
        self.read(listed(TWO))
        WorldsView.refresh_ready(page)
        page.ready_steps.fail.assert_not_called()

    def test_a_list_with_a_world_left_out_forgets_no_picture(self):
        from sharever_connect.views.worlds import WorldsView
        page, pictures = self.page(), MagicMock()
        page.window = lambda: NS(pictures=pictures)
        self.read(listed(ONE, TWO))
        self.read(listed(TWO, whole=False))
        WorldsView.prune_pictures(page, [], True)
        pictures.prune.assert_not_called()
        self.read(listed(TWO))
        WorldsView.prune_pictures(page, [], True)
        pictures.prune.assert_called_once()

    def test_getting_ready_ends_with_its_world(self):
        from sharever_connect.views.ready_host import FILES, ReadyToHost
        mods = MagicMock()
        run = ReadyToHost(NS(social=self.model, crew=MagicMock(), client_mods=mods), None)
        self.read(listed(ONE, TWO))
        run.runs[ONE] = {"world": {"worldId": ONE, "name": "Zzone", "modsCount": 1}, "latest": None, "mods_asked": False}
        run._set(ONE, "working", FILES)
        self.lose()
        run.tick()
        mods.track.assert_not_called()
        self.assertEqual((run.runs, run.states), ({}, {}))

    def test_the_worlds_page_forgets_what_a_start_waited_for(self):
        from sharever_connect.views.web_worlds import WebWorlds
        self.session.crew_replicas = self.session.app_parity = True
        host = QObject()
        host.window = lambda: None
        mods = MagicMock()
        web = WebWorlds(NS(social=self.model, client_mods=mods, crew=None, hosting=None, ui=None), host)
        self.assertTrue(web.available)

        def load(answer):
            self.site.answers["worlds/list"] = answer
            self.at += 10
            web.loaded_at = 0.0
            self.assertTrue(web.load())
            self.settle(self.model)

        load(listed(ONE, TWO))
        web.blocked = {"worldId": ONE, "title": "Zzone can't start here", "text": "", "actions": ()}
        load(listed(TWO, whole=False))
        mods.drop_worlds.assert_not_called()
        self.assertIsNotNone(web.blocked)
        load(listed(TWO))
        self.assertIsNone(web.blocked)


if __name__ == "__main__":
    unittest.main()
