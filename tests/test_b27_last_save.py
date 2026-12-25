"""build27 review: the last PC with the newest save, whose PC a copy is on, a takeover from an older save, leaves that
never end, and the way out that is always there. The real sender, log and copies in temp folders; sharever.app and
Sharever Network are fakes (tests.test_b27_leave_real)."""

import shutil
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import save_guard
from sharever_connect.components import Dialog
from sharever_connect.handover_log import HandoverLog
from sharever_connect.network_link import HandoverTransport
from sharever_connect.save_guard import (BACK, ELSEWHERE, FORKED, HELD, HERE, NONE, PACKING, RUNNING, UNKNOWN, UNPACKED,
                                         UNREADABLE, UNSENDABLE, UNSURE, Newest)
from sharever_connect.social import SocialError
from sharever_connect.views import save_first, world_menu
from sharever_connect.views.web_worlds import WebWorlds
from sharever_connect.views.world_menu import WorldMenu
from sharever_network.backend import OWNED_BY_YOU
from sharever_network.supervisor import NetworkSupervisor
from tests import test_b27_leave_real as real   # as a module: its own tests don't run twice
from tests.test_b27_delete_leave import FakeFriends, accepted, wait_for
from tests.test_b27_leave_real import ANNA, CREW_LEAVE, FRIENDS, ONE, WORLD_LEAVE

LAPTOP = {"deviceId": "dev-laptop", "name": "Laptop", "connected": True, "mayHost": True}


class Case(real.Base):
    def received(self):
        """This PC never hosted the world; another PC sent it the newest save. Its SHA-256."""
        self.packed_world()
        package = self.root / "arrived.zip"
        shutil.copy(self.sender.paths[ONE], package)
        self.worlds.clear()
        shutil.rmtree(self.install)
        shutil.rmtree(self.root / "out")
        (self.root / "handover.json").unlink()
        self.start_connect()
        self.sender.tick(self.stopped)
        self.crew.store.accept(ONE, package)
        return self.crew.store.newest(ONE)["sha256"]

    def ask_again(self):
        self.crew.__dict__.pop("copies_listed", None)

    def pages(self):
        return SimpleNamespace(
            view=None, card=SimpleNamespace(inspect=("x", "", "")), source=lambda: ("web", FRIENDS),
            worlds_view=lambda: None, window=lambda: None,
            ctx=SimpleNamespace(social=self.site, toast=lambda *a: self.toasts.append(a), crew=self.crew,
                                leaving=self.leaving, open_view=lambda *a: None))

    def run_leave(self, drive):
        def exec_(dialog):
            self.addCleanup(dialog.deleteLater)
            drive(dialog)
            return accepted(dialog)

        with patch.object(world_menu.LeaveDialog, "exec", exec_), patch.object(save_first.DecideDialog, "exec", exec_):
            WorldMenu(self.pages()).run("leave")

    def give_up(self, dialog, quiet=False):
        """The way out with one press: the main button (never a send here), or Leave without a copy (``quiet``). True
        when the dialog had it."""
        guard = dialog.guard
        guard.look()
        saves = bool(guard.saves())
        self.assertEqual(dialog.without_button.isHidden(), not saves or dialog.running_now() is not None)
        if dialog.confirm_button.text() == save_first.GO_THERE:
            return False
        if saves and (quiet or dialog.confirm_button.text() == save_first.SEND_LEAVE or
                      not dialog.confirm_button.isEnabled()):
            self.assertTrue(dialog.without_button.isEnabled())
            dialog.without_button.click()
            return True
        self.assertTrue(dialog.confirm_button.isEnabled(), "a dead end")
        self.assertIn(dialog.confirm_button.text(), (save_first.KEEP_LEAVE,) if saves else ("Leave world", "Leave crew"))
        with patch.object(save_first, "copies_folder", lambda: self.root / "copies"):
            dialog.confirm_button.click()
        self.assertTrue(wait_for(lambda: guard.state != "copying"))
        return True


# 1. The last PC that has the newest save ---------------------------------------------------------------------------
class LastHolder(Case):
    def test_a_received_newest_save_is_safe_only_on_someone_elses_pc(self):
        sha256 = self.received()
        self.assertEqual((self.where().state, self.where().why), (UNSURE, save_guard.ONLY_COPY), "nobody lists it")
        for owned, state in ((None, UNSURE), (True, UNSURE), (False, ELSEWHERE)):   # key missing, true, false
            with self.subTest(owned=owned):
                self.cloud.rows.clear()
                self.ask_again()
                self.cloud.list_copy(ONE, sha256, role="source", epoch=4, **({} if owned is None else {"ownedByYou": owned}))
                self.assertEqual(self.where().state, state)
        self.cloud.rows[ONE][0]["ownedByYou"] = "yes"   # an odd answer is no answer
        self.ask_again()
        self.assertEqual(self.where().state, UNSURE)

    KEYS = (("missing", {}), (True, True), (False, False), ("odd", "yes"), ("odd number", 1))

    def keys(self):
        """Every mix of the two answers sharever.app may give about a row, as (owned, available, the row's keys)."""
        for owned, own in self.KEYS:
            for there, available in self.KEYS:
                more = {**({} if own == {} else {"ownedByYou": own}), **({} if available == {} else {"available": available})}
                yield owned, there, more

    def test_a_received_save_with_every_mix_of_the_keys(self):
        sha256 = self.received()
        for owned, there, more in self.keys():
            with self.subTest(owned=owned, available=there):
                self.cloud.rows.clear()
                self.ask_again()
                self.cloud.list_copy(ONE, sha256, role="source", epoch=4, deviceId="dev-x", **more)
                self.assertEqual(self.where().state, ELSEWHERE if owned is False and there is not False else UNSURE)

    def test_a_save_made_here_with_every_mix_of_the_keys(self):
        self.packed_world()
        self.confirm()
        self.cloud.pcs = ["dev-laptop"]
        for owned, there, more in self.keys():
            with self.subTest(owned=owned, available=there):
                self.cloud.rows.clear()
                self.ask_again()
                self.cloud.list_copy(ONE, self.sender.latest[ONE]["sha256"], deviceId="dev-x", **more)
                self.assertEqual(self.where().state, HERE if there is False or owned is True else
                                 BACK if owned is False else UNSURE)

    def test_one_of_several_pcs_is_enough(self):
        sha256 = self.received()
        for owned, there in ((False, False), (True, True), (False, True)):
            self.cloud.list_copy(ONE, sha256, role="crew_replica", epoch=4, ownedByYou=owned, available=there)
        self.assertEqual(self.where().state, ELSEWHERE)

    def test_the_newest_save_went_away_with_its_pc(self):
        """This PC has an older save, and nobody the newest: its own may be the newest one left."""
        self.packed_world()
        self.confirm()
        self.retired.add((ONE, 4))
        self.cloud.list_copy(ONE, "b" * 64, role="source", epoch=5, ownedByYou=False, available=True)
        self.assertEqual(self.where().state, ELSEWHERE)
        self.cloud.rows[ONE][-1]["available"] = False
        self.ask_again()
        where = self.where()
        self.assertEqual((where.state, where.why, where.can_copy), (UNSURE, save_guard.LAST_LOST, True))
        self.run_leave(lambda dialog: self.assertTrue(self.give_up(dialog)))
        self.assertEqual(self.site.calls, [WORLD_LEAVE])
        self.cloud.rows[ONE][0].update(ownedByYou=False, available=True)   # someone else still has this older one
        self.ask_again()
        self.assertEqual(self.where().state, ELSEWHERE)

    def test_the_newest_save_listed_for_an_earlier_sign_in_of_this_pc_is_the_one_here(self):
        """24 Dec: after a new sign-in sharever.app listed the newest save for the PC's old sign-in, and Connect said it
        was on a PC that isn't there anymore. The SHA-256 is this PC's own."""
        sha256 = self.received()
        for made_here in (False, True):
            with self.subTest(made_here=made_here):
                if made_here:
                    self.crew.store = real.ReplicaStore(self.root / "none")
                    self.packed_world()
                    sha256 = self.sender.latest[ONE]["sha256"]
                    self.retired.add((ONE, 4))
                self.cloud.rows.clear()
                self.ask_again()
                self.cloud.list_copy(ONE, sha256, role="source", epoch=5, deviceId="old-sign-in", ownedByYou=True,
                                     available=False)
                self.cloud.list_copy(ONE, sha256, epoch=5, deviceId="this-pc", ownedByYou=True, available=True)
                where = self.where()
                self.assertNotIn(where.why, (save_guard.LAST_LOST, save_guard.WENT_ON, save_guard.ON_YOUR_PC))
                self.assertTrue(where.surely_newest and where.can_copy)
                self.cloud.list_copy(ONE, sha256, epoch=5, deviceId="dev-anna", ownedByYou=False, available=True)
                self.ask_again()
                self.assertTrue(self.where().safe, "someone else has that very save")

    def test_how_far_behind_the_others_are(self):
        self.packed_world()
        sha256 = self.sender.latest[ONE]["sha256"]
        words = lambda: (self.ask_again(), save_guard.crew_copy_words(self.crew, ONE))[1]   # noqa: E731
        self.assertEqual(words(), "")
        self.cloud.list_copy(ONE, sha256, role="source", epoch=4, at="2026-12-23T10:40:00Z", ownedByYou=True, available=True)
        self.assertEqual(words(), "Sharever lists no copy of it with anyone else.")
        self.cloud.list_copy(ONE, "b" * 64, epoch=4, at="2026-12-23T10:00:00Z", ownedByYou=False, available=True)
        self.assertEqual(words(), "The newest copy anyone else has is 40 minutes older.")
        self.cloud.list_copy(ONE, "c" * 64, epoch=4, at="2026-12-23T10:39:00Z", ownedByYou=False, available=False)
        self.assertEqual(words(), "The newest copy anyone else has is 40 minutes older.", "one that is gone doesn't count")
        self.cloud.list_copy(ONE, "d" * 64, epoch=4, at="2026-12-23T10:20:00Z", available=True)
        self.assertEqual(words(), "", "nobody said whose that one is")

    def test_a_received_older_save_while_the_newest_is_gone(self):
        sha256 = self.received()
        self.cloud.list_copy(ONE, sha256, role="crew_replica", epoch=4, ownedByYou=True, available=True)
        self.cloud.list_copy(ONE, "b" * 64, role="source", epoch=5, ownedByYou=False, available=False)
        self.assertEqual((self.where().state, self.where().why), (UNSURE, save_guard.LAST_LOST))
        self.cloud.list_copy(ONE, "b" * 64, role="crew_replica", epoch=5, ownedByYou=False, available=True)
        self.ask_again()
        self.assertEqual(self.where().state, ELSEWHERE)

    def test_a_newer_save_of_another_pc_frees_an_older_copy(self):
        sha256 = self.received()
        self.cloud.list_copy(ONE, sha256, role="source", epoch=4, at="2026-12-23T10:00:00Z")
        self.cloud.list_copy(ONE, "b" * 64, role="source", epoch=4, at="2026-12-23T11:00:00Z")
        self.assertEqual(self.where().state, ELSEWHERE)
        self.cloud.rows[ONE][1]["createdAt"] = "2026-12-23T09:00:00Z"
        self.ask_again()
        self.assertEqual(self.where().state, UNSURE)

    def test_a_received_copy_can_be_kept_and_the_world_left_without_it(self):
        self.received()
        self.run_leave(lambda dialog: self.assertTrue(self.give_up(dialog)))
        self.assertEqual(self.site.calls, [WORLD_LEAVE])
        self.assertEqual(len(list((self.root / "copies").glob("*.zip"))), 1)
        self.assertIsNotNone(self.crew.store.newest(ONE), "the save stays on this PC")

    def test_sharever_app_is_asked_again_right_before_a_waiting_leave_goes_out(self):
        self.packed_world()
        self.confirm()
        self.assertEqual(self.where().state, BACK)
        self.ask_leave()
        self.cloud.rows.clear()   # that PC is gone since; the answer of a moment ago still says it isn't
        self.leaving.tick()
        self.still_in()
        self.assertEqual(self.where().state, HERE, "it goes back again, to somebody who is there")

    def test_the_direct_leaves_ask_again_too(self):
        self.packed_world()
        self.confirm()
        self.assertEqual(self.where().state, BACK)
        self.cloud.rows.clear()
        went = []
        ctx = SimpleNamespace(crew=self.crew)
        save_first.leave_or_ask(ctx, [(ONE, "Island")], {}, lambda: went.append("left"), lambda: went.append("asks"))
        self.assertEqual(went, ["asks"])
        self.assertEqual(save_first.held_back(ctx, {})([(ONE, "Island")]), [ONE])

    def test_without_an_answer_a_confirmed_save_isnt_counted_as_back(self):
        self.packed_world()
        self.confirm()
        self.cloud.down = True
        where = self.where()
        self.assertEqual((where.state, where.why, where.can_copy), (UNSURE, save_guard.CANT_ASK, True))
        asked = len(self.cloud.asked)
        self.where()
        self.assertEqual(len(self.cloud.asked), asked, "one try for a while, not one for each world")


# 2. The account's own PCs --------------------------------------------------------------------------------------------
class OwnPCs(Case):
    def test_whose_pc_confirmed_it(self):
        self.packed_world()
        self.cloud.pcs = ["dev-laptop"]
        for owned, state in ((None, UNSURE), (True, HERE), (False, BACK)):   # key missing, true, false
            with self.subTest(owned=owned):
                self.cloud.rows.clear()
                self.ask_again()
                self.confirm(**({} if owned is None else {"ownedByYou": owned}))
                self.assertEqual(self.where().state, state)
        self.cloud.rows.clear()
        self.ask_again()
        self.confirm()
        self.assertEqual(self.where().why, save_guard.CANT_TELL, "said plainly, and the player chooses")

    def test_without_another_pc_on_the_account_a_copy_is_someone_elses(self):
        self.packed_world()
        self.confirm()
        self.assertEqual(self.where().state, BACK)

    def test_an_account_whose_pcs_cant_be_read_counts_nothing(self):
        self.packed_world()
        self.confirm()
        answer = self.cloud.parity
        for devices in ([], [{"deviceId": "dev-a"}], None):
            with self.subTest(devices), patch.object(self.cloud, "parity", lambda path, body: {"devices": devices}
                                                     if path == "devices/list" else answer(path, body)):
                self.assertEqual(save_guard.newest(self.crew, ONE, "now").state, UNSURE)

    def test_my_own_pc_is_never_offered_and_never_gets_the_waiting_save(self):
        self.cloud.pcs = ["DEV-Laptop"]
        self.net.online = [LAPTOP, ANNA]
        found = []
        save_guard.look(self.crew, ONE, found.extend)
        self.assertEqual(found, [ANNA])
        self.cloud.pcs = []   # not in devices/list, but the network's list says so itself
        self.crew.owners = None
        self.net.online = [{**LAPTOP, "yours": True}, {**ANNA, "yours": False}]
        found.clear()
        save_guard.look(self.crew, ONE, found.extend)
        self.assertEqual([member["name"] for member in found], ["Anna"])

    def test_what_the_network_says_about_a_pc_reaches_the_choice(self):
        client = SimpleNamespace(put_session=lambda session: {"sessions": []})
        net = NetworkSupervisor.__new__(NetworkSupervisor)
        net._lock, net._tickets, net._peers_seen, net._last_status = threading.RLock(), {}, {}, None
        net.strict_hosts, net._set = lambda: False, lambda *a, **k: None
        net._push(client, {"worldId": ONE, "role": "guest"}, [
            {"deviceId": "dev-laptop", "mayHost": True, OWNED_BY_YOU: True, "somethingNew": [1]},
            {"deviceId": "dev-anna", "mayHost": True, OWNED_BY_YOU: False}, {"deviceId": "dev-bence", "mayHost": True},
            {"deviceId": "dev-odd", "mayHost": True, OWNED_BY_YOU: "yes"}])
        shown = SimpleNamespace(peers_seen=net.peers_seen, status=lambda: {"members": [
            {"deviceId": f"dev-{name}", "name": name, "state": "connected", "worlds": [ONE]}
            for name in ("laptop", "anna", "bence", "odd")]})
        members = HandoverTransport.members(shown, ONE)
        self.assertEqual([member.get("yours") for member in members], [True, False, None, None])
        self.assertEqual([member["name"] for member in save_guard.choices(members)], ["anna", "bence", "odd"])

    def seeds(self):
        """Worlds' look at the saves on their way (WebWorlds.check_seeds)."""
        said = []
        view = SimpleNamespace(
            available=True, draw=lambda: None, by_id=lambda: {},
            ctx=SimpleNamespace(crew=self.crew, toast=lambda *words: said.append(words)),
            social=SimpleNamespace(call=lambda path, body, then, _action: then(self.cloud.parity(path, body), None, None)
                                   or True))
        WebWorlds.check_seeds(view)
        return said

    def test_a_copy_on_my_own_pc_doesnt_end_the_send_to_the_other_one(self):
        self.packed_world()
        self.cloud.pcs = ["dev-laptop"]
        self.ask_leave()
        self.net.online = [ANNA, LAPTOP]
        self.at += save_guard.LOOK_EVERY
        self.tick()
        sha256 = self.sender.latest[ONE]["sha256"]
        self.assertEqual(self.net.offered[-1][::2], (ONE, ("dev-anna",)))
        self.cloud.list_copy(ONE, sha256)   # somebody has it: the laptop, but nobody says so
        self.assertEqual(self.seeds(), [])
        self.tick()
        self.still_in()
        self.net.transfers = [{"direction": "send", "worldId": ONE, "sha256": sha256, "state": "offered", "timesServed": 1}]
        self.assertEqual(len(self.seeds()), 1)
        self.assertTrue(HandoverLog(self.root / "handover.json").confirmed[ONE]["theirs"], "kept over a restart")
        self.tick()
        self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def test_a_copy_known_to_be_only_mine_is_never_the_crews(self):
        self.packed_world()
        self.cloud.list_copy(ONE, self.sender.latest[ONE]["sha256"], ownedByYou=True)
        self.assertEqual(self.seeds(), [])
        self.assertEqual(self.where().state, HERE)
        self.cloud.list_copy(ONE, self.sender.latest[ONE]["sha256"], ownedByYou=False)
        self.assertEqual(len(self.seeds()), 1)
        self.ask_again()
        self.assertEqual(self.where().state, BACK)


# 3. Another PC went on from an older save ----------------------------------------------------------------------------
class WentOn(Case):
    def test_a_takeover_without_a_confirm_is_said_and_can_be_copied_and_left(self):
        self.packed_world()
        self.retired.add((ONE, 4))
        where = self.where()
        self.assertEqual((where.state, where.why, where.can_copy), (FORKED, save_guard.WENT_ON, True))
        self.ask_leave()
        self.tick()
        self.still_in()
        self.run_leave(lambda dialog: self.assertTrue(self.give_up(dialog)))
        self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def test_a_confirmed_save_stays_confirmed_after_the_next_hosts_save_and_a_restart(self):
        self.packed_world()
        self.confirm()
        self.retired.add((ONE, 4))
        self.log.begin(ONE, "crew", "f" * 64)   # the next host's save came here: its steps replace the old ones
        self.start_connect()
        self.sender.tick(self.stopped)
        self.cloud.rows.clear()
        self.assertEqual(self.where().state, ELSEWHERE)

    def test_delete_says_it_too(self):
        self.packed_world()
        self.retired.add((ONE, 4))
        ctx = SimpleNamespace(crew=self.crew, toast=lambda *a: None)
        dialog = world_menu.DeleteWebDialog(None, "Island", ctx, ONE, only_here=True)
        self.addCleanup(dialog.deleteLater)
        dialog.guard.look()
        self.assertIn(save_guard.WENT_ON, dialog.guard.status.text())
        dialog.field.setText("Island")
        self.assertTrue(dialog.confirm_button.isEnabled(), "it only warns")


# 4. The newest save is on the player's own other PC ---------------------------------------------------------------------
class OnMyOtherPC(Case):
    """Someone else has the older save this PC knows; the newest one only a second PC of this account has."""
    NEWEST = "b" * 64

    def older_elsewhere(self, sha256):
        self.cloud.list_copy(ONE, sha256, epoch=4, deviceId="dev-anna", ownedByYou=False, available=True)

    def laptop(self, sha256=NEWEST, epoch=5, **more):
        self.cloud.list_copy(ONE, sha256, role="source", epoch=epoch, deviceId="dev-laptop",
                             **{"ownedByYou": True, "available": True, **more})

    def made_here(self):
        self.packed_world()
        self.sender.confirmed(ONE, self.sender.latest[ONE]["sha256"])
        self.older_elsewhere(self.sender.latest[ONE]["sha256"])

    def cases(self):
        """(name, what this PC has) of every way this PC knew an older save, each on a clean PC."""
        def nothing():
            self.sender.recovered = True

        for name, prepare in (("made here, epoch over", lambda: (self.made_here(), self.retired.add((ONE, 4)))),
                              ("made here, not told yet", self.made_here),
                              ("received", lambda: self.older_elsewhere(self.received())), ("never here", nothing)):
            with self.subTest(name):
                self.setUp()
                prepare()
                self.assertTrue(self.where().safe, "without a newer one")
                self.ask_again()
                yield name

    def test_leaving_isnt_safe_and_says_where_the_save_is(self):
        for _name in self.cases():
            self.laptop()
            where = self.where()
            self.assertEqual((where.state, where.why, where.yours, where.can_copy, where.can_give_up),
                             (UNSURE, save_guard.ON_YOUR_PC, True, False, True))

    def test_with_every_answer_about_the_newest_one(self):
        for _name in self.cases():
            older = list(self.cloud.rows.get(ONE, ()))
            for owned, there, safe in ((True, None, False), (True, True, False), (False, True, True), (False, None, True),
                                       (None, True, True), (None, None, True)):   # nobody said whose: nobody waits
                with self.subTest(owned=owned, available=there):
                    self.cloud.rows[ONE] = list(older)
                    self.ask_again()
                    self.cloud.list_copy(ONE, self.NEWEST, role="source", epoch=5,
                                         **({} if owned is None else {"ownedByYou": owned}),
                                         **({} if there is None else {"available": there}))
                    where = self.where()
                    self.assertEqual((where.safe, where.why == save_guard.ON_YOUR_PC), (safe, not safe))

    def test_somebody_else_with_it_makes_it_safe(self):
        for more in ({"available": True}, {}):   # and an answer that leaves "available" out holds nobody
            for _name in self.cases():
                self.laptop()
                self.cloud.list_copy(ONE, self.NEWEST, epoch=5, ownedByYou=False, **more)
                self.assertTrue(self.where().safe)

    def test_a_waiting_leave_stays_and_ends_by_itself_once_somebody_else_has_it(self):
        for _name in self.cases():
            self.laptop()
            key = self.ask_leave()
            self.tick()
            self.still_in()
            self.assertTrue(self.leaving.needs_player(key))
            self.assertIn(save_guard.ON_YOUR_PC, self.leaving.words(key)[1])
            self.cloud.list_copy(ONE, self.NEWEST, epoch=5, ownedByYou=False, available=True)
            self.ask_again()   # the answer of a moment ago is used for 20 seconds only
            self.at += save_guard.LOOK_EVERY
            self.tick()
            self.assertEqual(self.site.calls, [WORLD_LEAVE])
            self.assertFalse(self.left[0]["without"])

    def test_the_last_look_before_a_leave_sees_it(self):
        for _name in self.cases():
            self.assertTrue(self.where().safe)
            self.ask_leave()
            self.laptop()   # since the look before, whose answer is still kept
            self.leaving.tick()
            self.still_in()
            went, ctx = [], SimpleNamespace(crew=self.crew)
            save_first.leave_or_ask(ctx, [(ONE, "Island")], {}, lambda: went.append("left"), lambda: went.append("asks"))
            self.assertEqual(went, ["asks"])
            self.assertEqual(save_first.held_back(ctx, {})([(ONE, "Island")]), [ONE])

    def test_the_way_out_says_where_the_save_stays_and_holds_for_that_save_only(self):
        for _name in self.cases():
            self.laptop()

            def out(dialog):
                guard = dialog.guard
                guard.look()
                self.assertEqual(guard.warning.text(), "The newest save of Island is on your other PC, not on this one.")
                self.assertEqual((guard.status.text(), guard.saves()), ("", []), "nothing newer here: no save words")
                self.assertTrue(self.give_up(dialog))

            self.run_leave(out)
            self.assertEqual(self.site.calls, [WORLD_LEAVE])
            chosen = {ONE: self.where()}
            self.laptop("c" * 64, epoch=6)
            self.assertEqual(save_first.held_back(SimpleNamespace(crew=self.crew), chosen)([(ONE, "Island")]), [ONE])

    def test_a_crew_is_left_the_same_way(self):
        for _name in self.cases():
            self.laptop()
            view, shown = FakeFriends(SimpleNamespace(crew=self.crew, leaving=self.leaving, toast=lambda *a: None)), []

            def exec_(dialog):
                self.addCleanup(dialog.deleteLater)
                dialog.guard.look()
                shown.append(dialog.guard.warning.text())
                self.assertEqual(dialog.confirm_button.text(), "Leave crew")
                self.assertTrue(self.give_up(dialog))
                return accepted(dialog)

            with patch.object(save_first.LeaveCrewDialog, "exec", exec_):
                view.leave(self.crew_of(ONE))
            self.assertEqual((view.left, shown), ([real.CREW_ID], [save_first.on_your_pc_text([f"World {ONE[0]}"])]))

    def test_two_worlds_of_a_crew_each_say_where_their_save_is(self):
        self.made_here()
        self.laptop()
        guard = save_first.SaveFirst(SimpleNamespace(crew=self.crew), [(ONE, "Island"), (real.TWO, "Ragna")], {},
                                     leaving=True)
        self.addCleanup(guard.deleteLater)
        stay, there = " " + save_first.SAVES_STAY, save_first.on_your_pc_text(["Island"])
        for state, files, warning in (
                (HELD, ("a",), "This PC may have the only copy of the newest save of Ragna." + stay + " " + there),
                (UNREADABLE, (), there + " Ragna: Why."),
                (PACKING, (), "This PC has the newest save of Ragna." + stay + " " + there)):
            with self.subTest(state):
                guard.looked_up({ONE: self.where(), real.TWO: Newest(state, "Why.", "m", files=files)})
                self.assertEqual(guard.warning.text(), warning)
        guard.stop()

    def test_delete_only_warns(self):
        for _name in self.cases():
            self.laptop()
            ctx = SimpleNamespace(crew=self.crew, toast=lambda *a: None)
            dialog = world_menu.DeleteWebDialog(None, "Island", ctx, ONE, only_here=True)
            self.addCleanup(dialog.deleteLater)
            dialog.guard.look()
            self.assertEqual(dialog.guard.status.text(), save_guard.ON_YOUR_PC)
            self.assertTrue(dialog.first_button.isHidden(), "nothing on this PC to send or copy")
            dialog.field.setText("Island")
            self.assertTrue(dialog.confirm_button.isEnabled())

    def test_removing_connect_never_calls_this_pcs_older_one_the_newest(self):
        from sharever_connect.views.removal import only_here
        for name in self.cases():
            if name == "never here":
                continue   # nothing of it to name
            ctx, found = SimpleNamespace(crew=self.crew, hosting=SimpleNamespace(engine=self.engine)), []
            self.laptop()
            only_here(ctx, found.append, "now")
            self.assertEqual(found, [[]])
            self.cloud.rows[ONE][-1].pop("available")   # nobody says that PC still has it: this one may be the last
            only_here(ctx, found.append, "now")
            self.assertEqual([(item["worldId"], item["sure"]) for item in found[-1]], [(ONE, False)])


# 5. Every leave ends ------------------------------------------------------------------------------------------------
class NoEndlessLeave(Case):
    def test_after_a_day_or_several_failed_tries_the_player_is_asked(self):
        self.packed_world()
        clock = [1_000_000.0]
        for name, wait in (("a day", lambda: clock.__setitem__(0, clock[0] + save_guard.LONG_WAIT)),
                           ("failed tries", lambda: self.leaving.live[key].update(tries=save_guard.LONG_TRIES))):
            with self.subTest(name):
                self.leaving = self.leaves(clock=lambda: clock[0])
                key = self.ask_leave()
                self.tick()
                self.assertFalse(self.leaving.needs_player(key))
                wait()
                self.at += save_guard.LOOK_EVERY
                self.tick()
                self.assertTrue(self.leaving.needs_player(key))
                line, why = self.leaving.words(key)
                self.assertEqual(line, save_guard.waiting_text(self.leaving.entries[key]), "it still goes back if it can")
                self.assertIn(save_guard.LONG_WHY, why)
        self.net.online = [ANNA]   # and it does, as soon as somebody is there
        self.at += save_guard.LOOK_EVERY
        self.tick()
        self.assertTrue(self.net.offered)
        self.still_in()
        self.run_leave(lambda dialog: self.assertTrue(self.give_up(dialog)))
        self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def test_a_damaged_package_is_packed_again_and_then_sent(self):
        self.packed_world()
        path = self.sender.paths[ONE]
        good = path.read_bytes()
        path.write_bytes(bytes(len(good)))   # the same size, other bytes
        self.ask_leave()
        self.net.online = [ANNA]
        for _ in range(12):
            self.at += 30
            self.tick(1)
        self.assertEqual(self.net.offered[-1][::2], (ONE, ("dev-anna",)), "a whole package went out")
        self.confirm()
        self.tick()
        self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def gone(self, ids):
        return save_guard.worlds_gone(self.cloud, ids)

    def test_a_world_the_account_isnt_in_anymore_ends_its_leave(self):
        self.packed_world()
        for name, answer, listed, down, ends in (
                ("still listed", SocialError("not_found", 404), [ONE], False, False),
                ("offline", None, [], True, False),
                ("no clear answer", SocialError("server_error", 500), [], False, False),
                ("not there anymore", SocialError("not_found", 404), [], False, True)):
            with self.subTest(name):
                self.cloud.answers, self.cloud.worlds, self.cloud.down = {ONE: answer}, listed, down
                self.leaving = self.leaves(gone=self.gone)
                self.ask_leave()
                self.tick()
                self.assertEqual(self.dropped, [save_guard.GONE] if ends else [])
                self.assertEqual(len(self.leaving.entries), 0 if ends else 1)
        self.still_in()

    def test_a_crew_leave_stops_waiting_for_such_a_world_only(self):
        self.packed_world()
        self.crews = [self.crew_of()]   # the crew lost it, and the player isn't in it either
        self.leaving = self.leaves(gone=self.gone)
        self.leaving.add("crew", real.CREW_ID, "Friday crew", "", [(ONE, "Island")])
        self.cloud.worlds = [ONE]
        self.tick()
        self.still_in()
        self.cloud.worlds, self.cloud.answers = [], {ONE: SocialError("forbidden", 403)}
        self.at += save_guard.GONE_EVERY
        self.tick()
        self.assertEqual(self.site.calls, [CREW_LEAVE])


# 6. A new sign-in ---------------------------------------------------------------------------------------------------
class NewSignIn(Case):
    def test_a_leave_of_an_earlier_sign_in_is_forgotten_with_a_word_that_names_nothing(self):
        said = []
        self.leaving = self.leaves(on_forgotten=lambda *words: said.append(words))
        self.packed_world()
        self.ask_leave()
        self.account = None
        self.tick()
        self.assertEqual((said, len(self.leaving.entries)), ([], 1), "signed out: it waits")
        self.account = "another-key"
        self.tick()
        self.assertEqual((said, self.leaving.entries, self.kept()), ([()], {}, []))
        self.still_in()


# Nobody is ever stuck ---------------------------------------------------------------------------------------------
class AlwaysAWayOut(Case):
    STATES = (HERE, PACKING, HELD, UNPACKED, UNREADABLE, UNSENDABLE, UNKNOWN, UNSURE, FORKED)

    def test_every_state_of_the_check_is_walked_here(self):
        names = {value for name, value in vars(save_guard).items() if name.isupper() and isinstance(value, str)
                 and value == name.lower()}
        self.assertEqual(names - {"theirs", "yours", "someone", "nobody"}, {*self.STATES, RUNNING, NONE, ELSEWHERE, BACK})

    def ways(self):
        """(name, what to do) of every place a player leaves from."""
        yield "world", lambda: self.run_leave(self.out)
        yield "a waiting leave", lambda: (self.ask_leave(), self.leaving.tick(), self.site.calls.clear(),
                                          self.run_leave(self.out))
        yield "crew", self.leave_crew

    def leave_crew(self):
        view = FakeFriends(SimpleNamespace(crew=self.crew, leaving=self.leaving, toast=lambda *a: None))

        def exec_(dialog):
            self.addCleanup(dialog.deleteLater)
            self.out(dialog)
            return accepted(dialog)

        with patch.object(save_first.LeaveCrewDialog, "exec", exec_):
            view.leave(self.crew_of(ONE))
        self.assertEqual(view.left, [real.CREW_ID])
        self.assertEqual(view.held_back([(ONE, "Island")]), [], "and the last look lets them go")
        self.site.calls.append(WORLD_LEAVE)

    quiet = False

    def out(self, dialog):
        self.assertTrue(self.give_up(dialog, self.quiet), "no way out")

    def walk(self, where, online=()):
        self.net.online = list(online)
        for name, go in self.ways():
            with self.subTest(where.state, way=name, mark=where.mark, online=bool(online)):
                self.site.calls.clear()
                self.leaving.entries.clear()
                self.leaving.live.clear()
                with patch.object(save_guard, "newest", lambda _crew, _world, ask=True: where), \
                        patch.object(save_guard, "keep_copy", lambda _crew, _world, _name, folder, _known: folder):
                    go()
                self.assertEqual(self.site.calls, [WORLD_LEAVE])

    def test_in_every_state_but_a_running_world(self):
        self.sender.recovered = True
        for self.quiet in (False, True):
            for state in self.STATES:
                for mark, files in (("m1", ("a file",)), ("", ())):   # a save that can be named and copied, or can't
                    self.walk(Newest(state, "Why.", mark, files=files))
            self.walk(Newest(UNSURE, "Why.", "m1", yours=True))
            self.walk(Newest(HERE, "", "m1"), online=(ANNA,))

    def test_a_running_world_says_to_stop_it_first(self):
        self.engine.run = SimpleNamespace(world=real.key_of(ONE))
        self.sender.recovered = True

        def drive(dialog):
            self.assertFalse(self.give_up(dialog))
            self.assertEqual(dialog.stop_first.text(), save_first.running_text(FRIENDS["name"]))
            self.assertTrue(dialog.confirm_button.isEnabled(), "it goes to the world")

        self.run_leave(drive)
        self.still_in()

    def test_for_real_offline_alone_damaged_and_with_an_unknown_owner(self):
        self.packed_world()
        self.cloud.pcs = ["dev-laptop"]

        def damaged():
            path = self.sender.paths[ONE]
            path.write_bytes(bytes(path.stat().st_size))

        for name, prepare in (("nobody else", lambda: None), ("unknown owner", self.confirm),
                              ("offline", lambda: setattr(self.cloud, "down", True)), ("damaged package", damaged)):
            with self.subTest(name):
                prepare()
                self.ask_again()
                self.site.calls.clear()
                self.run_leave(lambda dialog: self.assertTrue(self.give_up(dialog)))
                self.assertEqual(self.site.calls, [WORLD_LEAVE])
                self.assertTrue(real.world_saves.snapshots(self.worlds[real.key_of(ONE)]), "the save stays on this PC")

    def test_a_drive_that_never_answers_doesnt_hold_anyone(self):
        self.sender.recovered = True
        self.crew.spawn = lambda work, done: None
        with patch.object(save_first, "LOOK_LIMIT", 20), patch.object(save_first.QTimer, "singleShot",
                                                                      lambda _ms, *then: soon.append(then[-1])):
            soon, went = [], []

            def drive(dialog):
                dialog.guard.look()
                self.assertFalse(dialog.confirm_button.isEnabled())
                while soon:
                    soon.pop(0)()
                self.assertTrue(self.give_up(dialog))

            ctx = SimpleNamespace(crew=self.crew, toast=lambda *a: None, leaving=self.leaving)
            dialog = world_menu.LeaveDialog(None, "Island", "Bence", ctx, ONE, guarded=True, where={})
            self.addCleanup(dialog.deleteLater)
            drive(dialog)
            self.assertEqual(accepted(dialog), Dialog.DialogCode.Accepted)
            soon.clear()
            save_first.leave_or_ask(ctx, [(ONE, "Island")], dialog.accepted_saves(), lambda: went.append("left"),
                                    lambda: went.append("asks"))
            soon.pop()()
            self.assertEqual(went, ["left"])


if __name__ == "__main__":
    unittest.main()
