"""0.5.3: ARK's admin right without having to deal with a Steam account. The creator has it in their own worlds, a friend
the creator chose gets it by itself after a join, and the People tab says only what is true. Made-up people, fake site and
fake Steam accounts only."""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect import own_steam
from sharever_connect.ark_join import JoinStage, JoinTarget
from sharever_connect.components import Hint
from sharever_connect.own_steam import FINE, GIVEN, MISSING, NONE, OTHER, OwnSteam
from sharever_connect.social import Crew, Members, Person, SocialError
from sharever_connect.views import notify, own_admin, world_people
from sharever_connect.views.own_admin import AdminSwitch, NotAdminCard
from sharever_connect.views.world_people import WorldPeopleTab
from tests.test_gone_world import ONE, TWO, Case, listed
from tests.test_ingame_admins import FakePanel, texts
from tests.test_world_people_tab import FRIEND, OWNER, PLAYER, PeopleSocial
from tests.test_world_sets import ALICE, BOB
from tests.test_world_settings_tab import WORLD

ME = "acc-1"


class Plain:
    """Stands in for DPAPI: the file is readable, so a test can look into it."""

    def protect(self, data):
        return b"sealed:" + data

    def unprotect(self, data):
        return data.removeprefix(b"sealed:")


class Site:
    """worlds/in-game-admins and worlds/steam-id of a few worlds."""

    def __init__(self, **worlds):
        self.worlds = {name: {"owner": False, "admin": False, "steamIdSet": False, **row} for name, row in worlds.items()}
        self.sent, self.asked, self.error = [], [], None

    def parity(self, path, body):
        if self.error is not None:
            raise self.error
        world = self.worlds.get(body["worldId"])
        if world is None:
            raise SocialError("not_found", 404)
        if path == own_steam.PEOPLE:
            self.asked.append(body["worldId"])
            return {"people": [{"userId": "u-9", "admin": True, "steamIdSet": True}, {"userId": "u-1", "you": True, **world}]}
        assert path == own_steam.SET and body["steamId"], "never null: that would delete it"
        self.sent.append((body["worldId"], body["steamId"]))
        world["steamIdSet"] = True
        return {"ok": True}


class Store(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "own-steam.dpapi"
        self.own = OwnSteam(self.path, Plain())

    def test_a_press_wins_over_the_account_played_with_and_both_survive_a_restart(self):
        self.own.played(ME, BOB)
        self.own.played(ME, ALICE)
        self.assertEqual(self.own.known(ME), ALICE, "the one played with last")
        self.own.keep(ME, BOB)
        self.own.played(ME, ALICE)
        again = OwnSteam(self.path, Plain())
        self.assertEqual((again.known(ME), again.known("acc-2"), again.known(None)), (BOB, None, None))

    def test_a_broken_file_is_the_same_as_none(self):
        self.path.write_bytes(b"sealed:[1, 2")
        with self.assertLogs("sharever_connect.own_steam", "WARNING"):
            self.assertIsNone(self.own.known(ME))
        self.assertTrue(self.own.keep(ME, ALICE))
        self.assertFalse(self.own.keep(ME, "12345"), "not a Steam ID")

    def test_the_real_file_is_sealed_for_this_windows_user(self):
        real = OwnSteam(self.path)
        real.keep(ME, ALICE)
        self.assertNotIn(ALICE.encode(), self.path.read_bytes())
        self.assertEqual(OwnSteam(self.path).known(ME), ALICE)

    def test_only_someone_who_is_an_admin_in_ark_there_is_sent(self):
        site = Site(mine={"owner": True, "admin": True}, made={"admin": True}, plain={}, has={"admin": True, "steamIdSet": True})
        self.assertEqual(self.own.look(site, ME, "made"), MISSING)
        self.own.keep(ME, ALICE)
        self.assertEqual([self.own.look(site, ME, world) for world in ("mine", "made", "plain", "has")],
                         [GIVEN, GIVEN, NONE, FINE])
        self.assertEqual(site.sent, [("mine", ALICE), ("made", ALICE)], "an account a world has is never replaced")
        self.assertTrue(self.own.has(ME, "mine"))
        self.assertFalse(self.own.has(ME, "made"), "a member who leaves loses it there: asked again each time")

    def test_a_join_gives_it_and_another_account_is_only_said(self):
        site = Site(made={"admin": True})
        self.assertEqual(self.own.joined(site, ME, "made", ALICE), GIVEN)
        self.assertEqual(self.own.joined(site, ME, "made", ALICE), FINE)
        self.assertEqual(self.own.joined(site, ME, "made", BOB), OTHER)
        self.assertEqual(site.sent, [("made", ALICE)], "never switched by itself")

    def test_a_new_world_gets_the_account_it_was_joined_with(self):
        site = Site(one={"admin": True}, two={"admin": True})
        self.own.joined(site, ME, "one", ALICE)
        self.assertEqual(self.own.joined(site, ME, "two", BOB), GIVEN)
        self.assertEqual(site.sent, [("one", ALICE), ("two", BOB)])
        self.assertTrue(self.own.sent_known(ME, "two"))
        self.assertFalse(self.own.sent_known(ME, "one"), "that world has another one")

    def test_a_world_made_with_the_switch_off_gets_nothing_until_asked_for_there(self):
        site = Site(mine={"owner": True, "admin": True})
        self.own.keep(ME, ALICE)
        self.own.leave_out(ME, "mine")
        again = OwnSteam(self.path, Plain())
        self.assertEqual((again.look(site, ME, "mine"), again.settle(site, ME, "mine"), again.joined(site, ME, "mine", ALICE)),
                         (NONE, False, NONE))
        self.assertEqual(site.sent, [])
        again.leave_out(ME, "mine", False)
        self.assertEqual(again.look(site, ME, "mine"), GIVEN)

    def test_someone_else_signed_in_meanwhile_sends_nothing(self):
        site = Site(made={"admin": True})
        self.own.played(ME, ALICE)
        self.assertEqual(self.own.look(site, ME, "made", still=lambda: False), NONE)
        self.assertEqual(site.sent, [])

    def test_two_sharever_accounts_on_one_pc_stay_apart(self):
        site = Site(made={"admin": True})
        self.own.played(ME, ALICE)
        self.assertEqual(self.own.look(site, "acc-2", "made"), MISSING)
        self.assertEqual(site.sent, [])


class Model(Case):
    """Through the real SocialModel and its worker."""

    def setUp(self):
        super().setUp()
        self.people = Site(**{ONE: {"owner": True, "admin": True}, TWO: {"admin": True}})
        self.order = []
        plain = self.site.parity

        def parity(path, body, *more, **named):
            if path in (own_steam.PEOPLE, own_steam.SET):
                self.order.append(path)
                return self.people.parity(path, body)
            return plain(path, body, *more, **named)
        self.site.parity = parity
        self.model.own_steam = OwnSteam(None)
        self.heard = []
        self.model.rights.connect(lambda *what: self.heard.append(what))

    def owns(self, *world_ids):
        self.model.worlds_owned = (self.model.account(), world_ids)

    def test_a_start_waits_only_a_moment_for_a_slow_answer_and_only_for_your_own_world(self):
        self.model.own_steam.keep(self.model.account(), ALICE)
        self.owns(ONE)
        held, slow = threading.Event(), self.site.parity
        self.addCleanup(held.set)
        self.site.parity = lambda *a, **k: (held.wait(20), slow(*a, **k))[1]
        with patch("sharever_connect.social_qt.SETTLE_WAIT", 0.05):
            at = time.monotonic()
            self.assertEqual(self.model._settled(ONE, lambda: "ok")(), "ok")
            self.assertLess(time.monotonic() - at, 2)
        held.set()
        for thread in [t for t in threading.enumerate() if t.name == "own-steam"]:
            thread.join(5)
        self.assertEqual(self.people.sent, [(ONE, ALICE)], "it still arrives")
        self.order.clear()
        self.assertEqual(self.model._settled(TWO, lambda: "ok")(), "ok")
        self.assertEqual(self.order, [], "a world of somebody else costs its start nothing")

    def test_a_site_without_the_route_is_asked_once(self):
        self.model.own_steam.keep(self.model.account(), ALICE)
        self.owns(ONE)
        self.people.error = SocialError("not_found", 404)
        for _ in range(3):
            self.model._settled(ONE, lambda: None)()
        self.assertEqual(len(self.order), 1)

    def test_signing_in_as_someone_else_before_the_answer_keeps_nothing(self):
        first = self.model.account()
        self.session.device_id = "pc-2"
        self.assertFalse(self.model.keep_own_steam(ALICE, account=first))
        self.settle(self.model)
        self.assertIsNone(self.model.known_steam())
        self.model.joined_with(TWO, ALICE, "Zztwo", first)
        self.settle(self.model)
        self.assertEqual((self.people.sent, self.model.known_steam()), ([], None))

    def test_a_world_of_this_pc_only_is_not_asked_about(self):
        self.read(listed(ONE, TWO))
        self.people.asked.clear()
        self.model.joined_with("613dd61d-1683-4022-a691-4919f2d121f2", ALICE)
        self.settle(self.model)
        self.assertEqual((self.people.asked, self.model.known_steam()), ([], ALICE))

    def test_a_start_is_asked_for_after_the_account_went_and_never_waits_for_its_success(self):
        self.model.own_steam.keep(self.model.account(), ALICE)
        self.owns(ONE)
        for error in (None, SocialError("network"), RuntimeError("boom")):
            self.people.error, self.people.sent = error, []
            self.people.worlds[ONE]["steamIdSet"] = False
            self.model.own_steam.mark(self.model.account(), ONE, on=False)
            self.order.clear()
            said = []
            started = self.model._settled(ONE, lambda: self.order.append("start") or "ok")
            with patch("sharever_connect.social_qt.log"):
                said.append(started())
            self.assertEqual((said, self.order[-1]), (["ok"], "start"), error)
        self.assertEqual(self.order[0], own_steam.PEOPLE)

    def test_a_press_gives_it_to_that_world_and_then_one_by_one_to_the_others(self):
        self.people.worlds[TWO] = {"owner": True, "admin": True, "steamIdSet": False}
        self.owns(ONE, TWO)
        others = []
        self.model.keep_own_steam(ALICE, others.append, first=ONE)
        self.settle(self.model)
        self.assertEqual((others, self.people.sent), ([1], [(ONE, ALICE)]))
        self.look((ONE, "owner"), (TWO, "owner"))
        self.assertEqual(self.people.sent, [(ONE, ALICE), (TWO, ALICE)])
        self.assertFalse(any(what[3] for what in self.heard), "your own worlds need no notice")

    def rows(self, *roles):
        return [{"worldId": world, "name": "Zztwo", "role": role} for world, role in roles]

    def look(self, *roles):
        self.model._look_rights(self.model.account(), self.rows(*roles))
        self.settle(self.model)

    def test_a_right_somebody_gave_you_is_said_once_and_asked_for_rarely(self):
        self.look((ONE, "owner"), (TWO, "player"))
        self.assertEqual(self.heard, [(TWO, "Zztwo", "missing", True)])
        self.assertTrue(self.model.wants_steam(TWO.upper()))
        self.look((TWO, "player"))
        self.assertEqual(len(self.people.asked), 1, "not again within half an hour")
        self.at += 1801
        self.look((TWO, "player"))
        self.assertEqual((len(self.people.asked), len(self.heard)), (2, 1), "said once")
        self.model.joined_with(TWO, ALICE, "Zztwo")
        self.settle(self.model)
        self.assertEqual(self.heard[-1], (TWO, "Zztwo", "given", True))
        self.assertFalse(self.model.wants_steam(TWO))
        self.assertEqual(self.people.sent, [(TWO, ALICE)])

    def test_a_join_where_you_are_no_admin_sends_nothing(self):
        self.people.worlds[TWO]["admin"] = False
        self.model.joined_with(TWO, ALICE)
        self.model.joined_with("513dd61d-1683-4022-a691-4919f2d121f2", ALICE)   # left, or blocked: not found
        self.settle(self.model)
        self.assertEqual((self.people.sent, self.heard), ([], []))

    def test_another_steam_account_is_said_once(self):
        for steam in (ALICE, BOB, BOB):
            self.model.joined_with(TWO, steam, "Zztwo")
            self.settle(self.model)
        self.assertEqual([what[2:] for what in self.heard], [("given", True), ("other", True)])
        self.assertEqual(self.people.sent, [(TWO, ALICE)])

    def test_nothing_that_is_logged_or_said_has_the_id(self):
        self.people.error = RuntimeError(f"steam {ALICE}")
        self.model.own_steam.keep(self.model.account(), ALICE)
        with self.assertLogs("sharever.social", "WARNING") as logged:
            self.assertFalse(self.model._settle_own(self.model.account(), ONE))
            self.model.joined_with(TWO, ALICE)
            self.settle(self.model)
        self.assertEqual(len(logged.output), 2)
        self.assertNotIn(ALICE, " ".join(logged.output))


class Tab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tab(self, people, *, role="owner", running=None, now=None, kept=None, members=(OWNER, PLAYER), friends=(FRIEND,),
            crew=None, steam=ALICE, sent_here=False):
        self.sent_here = sent_here
        self.social = PeopleSocial(members, friends)
        self.social.replies["worlds/in-game-admins"] = ({"people": people}, None, None)
        self.kept, self.given = kept, []
        self.social.known_steam = lambda: self.kept
        self.social.sent_my_steam = lambda world_id: self.sent_here
        self.social.keep_own_steam = lambda sid, done=None, **more: self.given.append((sid, more)) or (done and done(0)) or True
        web = {"worldId": WORLD, "role": role}
        if crew is not None:
            self.social.crews = (crew,)
            web.update(privacy="crew", crewId=crew.crew_id)
        self.panel = FakePanel(steam=steam)
        self.now = now
        self.panel.admin_now = lambda world, sid, done: done(self.now) or True
        self.toasts = []
        tab = WorldPeopleTab(("web", web), self.social, self.social.call, lambda *a: self.toasts.append(a), ingame=self.panel)
        tab.resize(900, 700)
        if running is not None:
            tab.set_running(running)
        self.addCleanup(tab.close)
        return tab

    def people(self, mine=True, theirs=None, their_steam=True):
        return [{"userId": "u-1", "displayName": "Ábel", "admin": True, "owner": True, "steamIdSet": mine, "you": True},
                {"userId": "u-3", "displayName": "Csaba", "admin": bool(theirs), "steamIdSet": their_steam}]

    def sent(self, path):
        return [body for called, body in self.social.calls if called == path]

    def button(self, tab, words):
        return next((b for b in tab.list_frame.findChildren(QPushButton) if b.text() == words), None)

    def test_one_card_says_only_what_is_true_for_the_creator(self):
        # A line stands under the name only while the switch alone would mislead: it counts from the next start.
        for running, now, line, hint in ((False, None, None, False), (True, "now", None, False),
                                         (True, "next", world_people.ARK_NEXT, True),
                                         (True, "unlisted", None, False), (True, None, None, False)):
            tab = self.tab(self.people(), running=running, now=now)
            shown = texts(tab.list_frame)
            self.assertTrue(tab.game_frame.isHidden())
            if line is not None:
                self.assertIn(line, shown[4:], (running, now))
            self.assertIs(world_people.HINT in shown, hint, (running, now))
            self.assertIs(world_people.ARK_NEXT in shown, line == world_people.ARK_NEXT)
            self.assertIn("Always", shown)

    def test_the_next_start_is_promised_only_for_the_account_this_pc_sent(self):
        for sent_here, promised in ((False, False), (True, True)):
            tab = self.tab(self.people(), running=True, now="unlisted", kept=ALICE, sent_here=sent_here)
            self.assertIs(world_people.ARK_NEXT in texts(tab.list_frame), promised)

    def test_a_switch_stays_as_it_was_set_until_the_list_says_so(self):
        tab = self.tab(self.people())
        answers, plain = [], self.social.call
        def slow(path, body, done, what):
            if path == "worlds/in-game-admin":
                answers.append(done)
                return True
            return plain(path, body, done, what)
        tab.call = slow
        tab.toggles["u-3"].click()
        self.assertTrue(tab.toggles["u-3"].isChecked())
        self.assertFalse(tab.toggles["u-3"].isEnabled(), "one change at a time")
        self.social.replies["worlds/in-game-admins"] = ({"people": self.people(theirs=True)}, None, None)
        answers.pop()({"ok": True}, None, None)
        self.assertTrue(tab.toggles["u-3"].isChecked() and tab.toggles["u-3"].isEnabled())
        self.assertEqual(tab.wanted, {})

    def test_an_invite_is_followed_by_the_right_with_the_tab_closed_meanwhile(self):
        tab = self.tab(self.people(), crew=self.CREW)
        waiting = []
        self.social.invite = lambda world, ids, done: waiting.append(done) or True
        tab.toggles["u-4"].click()
        with patch.object(world_people.shiboken6, "isValid", return_value=False):
            waiting.pop()(1, None)
        self.assertEqual(self.sent("worlds/in-game-admin"), [{"worldId": WORLD, "userId": "u-4", "admin": True}])
        self.assertIn("Dóra", self.toasts[-1][0])

    def test_a_friend_request_changes_the_row_at_once(self):
        tab = self.tab(self.people(), crew=self.CREW)
        self.social.friends = NS(friends=[FRIEND], outgoing=[Person("u-7", "Elek", "elek")])
        tab.follow_feed()
        self.assertIn(world_people.REQUESTED, texts(tab.list_frame))

    def test_without_your_account_it_never_says_you_are_one(self):
        tab = self.tab(self.people(mine=False), running=True)
        shown = texts(tab.list_frame)
        self.assertIn(world_people.ARK_MINE_MISSING, shown)
        self.assertIn("Not yet", shown)
        self.assertFalse({"Always", world_people.ARK_NEXT} & set(shown))
        self.assertEqual(self.sent("worlds/steam-id"), [], "opening the tab sends nothing")
        self.button(tab, world_people.ADD_MINE).click()
        self.assertEqual(self.sent("worlds/steam-id"), [{"worldId": WORLD, "steamId": ALICE}])
        self.assertEqual([(sid, more["has"]) for sid, more in self.given], [(ALICE, WORLD)])

    def test_an_account_known_here_goes_to_the_world_by_itself_once(self):
        self.tab(self.people(mine=False), kept=ALICE)
        self.assertEqual(self.given, [(None, {"first": WORLD})], "once, also when it didn't help")

    def test_with_steam_closed_the_press_says_why(self):
        tab = self.tab(self.people(mine=False), steam=None)
        self.button(tab, world_people.ADD_MINE).click()
        self.assertEqual((self.toasts[-1][:2], self.sent("worlds/steam-id")),
                         (("No Steam account found", own_admin.STEAM_OFF), []))

    def test_a_friend_can_be_switched_on_before_their_account_is_known(self):
        tab = self.tab(self.people(their_steam=False), running=True, now="now")
        self.assertTrue(tab.toggles["u-3"].isEnabled())
        self.social.replies["worlds/in-game-admins"] = ({"people": self.people(theirs=True, their_steam=False)}, None, None)
        tab.toggles["u-3"].click()
        self.assertEqual(self.sent("worlds/in-game-admin"), [{"worldId": WORLD, "userId": "u-3", "admin": True}])
        shown = texts(tab.list_frame)
        self.assertIn(world_people.ARK_WAITING, shown)
        self.assertNotIn(world_people.HINT, shown, "a restart alone wouldn't help them")
        self.assertEqual(self.toasts[-1][1], world_people.ASKED_THERE)

    def test_a_change_while_it_runs_works_from_the_next_start_until_that_start(self):
        tab = self.tab(self.people(), running=True, now="now")
        self.social.replies["worlds/in-game-admins"] = ({"people": self.people(theirs=True)}, None, None)
        tab.toggles["u-3"].click()
        self.assertIn(world_people.ARK_NEXT, texts(tab.list_frame))
        self.assertIn(world_people.HINT, texts(tab.list_frame))
        tab.set_running(False)
        self.assertNotIn(world_people.HINT, texts(tab.list_frame))
        tab.set_running(True)
        tab.follow_world(True)
        self.assertNotIn(world_people.ARK_NEXT, texts(tab.list_frame), "this start takes the list as it is")
        tab.follow_world(False)
        self.assertNotIn(world_people.HINT, texts(tab.list_frame))

    def test_alone_and_as_others_see_it(self):
        alone = self.tab(self.people()[:1], members=(OWNER,))
        self.assertEqual(alone.head.title.text(), "Only you")
        for role in ("admin", "player"):
            tab = self.tab([{**row, "you": row["userId"] == "u-3"} for row in self.people()], role=role)
            self.assertFalse(tab.toggles or tab.manager_toggles, role)
            self.assertIn("No", texts(tab.list_frame))
            self.assertEqual(tab.head.title.text(), "2 people")
            self.assertIsNone(tab.inviting, "Sharever takes an invite from the creator only")

    CREW = Crew("c-1", "Island", "owner", (OWNER, PLAYER, FRIEND, Person("u-7", "Elek", "elek")))

    def test_a_crew_member_without_a_place_gets_one_first(self):
        tab = self.tab(self.people(), crew=self.CREW)
        self.assertEqual(tab.head.title.text(), "4 people")
        tab.toggles["u-4"].click()
        self.assertEqual(self.social.invited, [(WORLD, ("u-4",))])
        self.assertEqual(self.sent("worlds/in-game-admin"), [{"worldId": WORLD, "userId": "u-4", "admin": True}])

    def test_a_crew_member_who_is_no_friend_stays_off_and_says_why(self):
        tab = self.tab(self.people(), crew=self.CREW)
        self.assertFalse(tab.toggles["u-7"].isEnabled() or tab.manager_toggles["u-7"].isEnabled())
        self.assertIn(world_people.FRIEND_FIRST, texts(tab.list_frame))
        asked = []
        self.social.add_friend = lambda handle, done: asked.append(handle) or done(None, None) or True
        self.button(tab, "Add friend").click()
        self.assertEqual((asked, self.toasts[-1][0]), (["elek"], "Friend request sent to Elek"))

    def test_nothing_is_half_done_quietly(self):
        tab = self.tab(self.people(), crew=self.CREW)
        self.social.replies["worlds/in-game-admin"] = (None, "Try again in a moment.", "network")
        tab.toggles["u-4"].click()
        self.assertEqual(self.toasts[-1], (world_people.ARK_UNCHANGED, "Try again in a moment.", "error"))
        self.assertFalse(tab.toggles["u-4"].isChecked())
        self.social.invite = lambda world, ids, done: done(0, "Only friends can be invited.") or True
        tab.manager_toggles["u-4"].click()
        self.assertEqual(self.toasts[-1][1], "Only friends can be invited.")
        self.assertFalse(tab.manager_toggles["u-4"].isChecked())
        self.assertTrue(tab.manager_toggles["u-4"].isEnabled(), "and can be tried again")
        self.assertEqual(self.sent("worlds/member-role"), [])

    def test_a_crew_player_without_a_place_isnt_shown_this_pcs_list(self):
        social = PeopleSocial((OWNER,))
        social.replies["worlds/in-game-admins"] = (None, "Not found.", "not_there")
        tab = WorldPeopleTab(("web", {"worldId": WORLD, "role": "player"}), social, social.call, lambda *a: None,
                             ingame=FakePanel(here=False))
        self.addCleanup(tab.close)
        self.assertTrue(tab.game_frame.isHidden())
        self.assertFalse(tab.list_frame.isHidden())

    def test_the_other_steam_account_is_a_quiet_item_and_asks_first(self):
        tab = self.tab(self.people(), kept=ALICE, running=True, now="now")
        item = next(a for a in tab.row_menus["u-1"].actions() if a.text() == world_people.OTHER_STEAM)
        item.trigger()
        self.assertEqual(self.toasts[-1][1], world_people.SIGN_IN_OTHER)
        self.panel.steam = BOB
        for answer, sent in ((False, []), (True, [{"worldId": WORLD, "steamId": BOB}])):
            with patch.object(world_people, "confirm", return_value=answer):
                tab.other_steam()
            self.assertEqual(self.sent("worlds/steam-id"), sent)
        self.assertNotIn(BOB, " ".join(texts(tab)))

    def test_removing_a_crew_member_says_they_can_still_play(self):
        tab = self.tab(self.people(), crew=self.CREW)
        with patch.object(world_people, "confirm", return_value=False) as asked:
            next(a for a in tab.row_menus["u-3"].actions() if a.text() == "Remove…").trigger()
        self.assertEqual(asked.call_args.args[2], world_people.REMOVE_CREW)

    def test_narrow_it_keeps_both_columns_and_explains_each_once(self):
        tab = self.tab(self.people(theirs=True))
        tab.show()
        for width, column in ((560, world_people.COLUMN_NARROW), (900, world_people.COLUMN)):
            tab.resize(width, 600)
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(tab.column(), column)
            self.assertLessEqual(tab.minimumSizeHint().width(), width)
            about = [mark.tip_text.split("\n")[0] for mark in tab.findChildren(Hint) if mark.isVisible()]   # each "?"
            self.assertEqual([about.count(words) for words in (world_people.MANAGES_ABOUT, world_people.IN_ARK_ABOUT)],
                             [1, 1])


class Panel(QObject):
    rights = Signal(str, str, str, bool)

    def __init__(self, kept=None, wants=False):
        super().__init__()
        self.kept, self.wants, self.calls, self.steam, self.reply = kept, wants, [], ALICE, None
        self.keeps, self.off = [], []

    def leave_out_steam(self, world_id):
        self.off.append(world_id)

    def steam_left_out(self, world_id):
        return world_id in self.off

    def account(self):
        return ME

    def known_steam(self):
        return self.kept

    def wants_steam(self, world_id):
        return self.wants

    def own_steam_id(self, done):
        done(self.steam)
        return True

    def keep_own_steam(self, steam_id, done=None, **more):
        self.keeps.append((steam_id, more.get("first") or more.get("has")))
        return True

    def call(self, path, body, done, what):
        self.calls.append((path, body))
        done(self.reply if path == own_steam.PEOPLE else {"ok": True}, None, None)
        return True


class Elsewhere(unittest.TestCase):
    """New world's switch, the line on a world's page, and the notices."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def switch(self, **more):
        model = Panel(**more)
        switch = AdminSwitch(NS(social=model, hosting=model))
        self.addCleanup(switch.close)
        switch.look()
        return model, switch

    def test_a_new_world_with_the_switch_on_gives_it_and_off_doesnt(self):
        model, switch = self.switch()
        self.assertTrue(switch.toggle.isChecked() and switch.toggle.isEnabled())
        self.assertEqual(model.keeps, [], "showing it gives nothing")
        switch.created(WORLD, False)
        self.assertEqual((model.keeps, model.off), ([], [WORLD]), "and no later start gives it either")
        switch.created(WORLD, True)
        self.assertEqual(model.keeps, [(ALICE, WORLD)])
        model = Panel()
        sheet = AdminSwitch(NS(social=model, hosting=model))   # New world's page never opened: the short sheet made it
        self.addCleanup(sheet.close)
        sheet.created(WORLD, True)
        self.assertEqual(model.keeps, [(ALICE, WORLD)])
        model, switch = self.switch(kept=BOB)
        self.assertEqual(switch.line.text(), own_admin.OTHER)
        switch.created(WORLD, True)
        self.assertEqual(model.keeps, [(None, WORLD)], "the one given before, not who is signed in")

    def test_with_steam_closed_the_switch_waits(self):
        model = Panel()
        model.steam = None
        switch = AdminSwitch(NS(social=model, hosting=model))
        self.addCleanup(switch.close)
        switch.look()
        self.assertFalse(switch.toggle.isEnabled())
        switch.created(WORLD, True)
        self.assertEqual(model.keeps, [])

    def card(self, role="owner", known=False, **more):
        model = Panel(**more)
        model.reply = {"people": [{"userId": "u-1", "you": True, "owner": True, "admin": True, "steamIdSet": known}]}
        toasts = []
        card = NotAdminCard(NS(social=model, hosting=model), model.call, lambda *a: toasts.append(a))
        self.addCleanup(card.close)
        card.show_for(("web", {"worldId": WORLD, "role": role}))
        return model, card, toasts

    def test_the_worlds_page_says_it_only_while_it_is_true(self):
        model, card, _ = self.card()
        self.assertFalse(card.isHidden())
        card.show_for(("web", {"worldId": WORLD, "role": "owner"}))
        self.assertEqual(len(model.calls), 1, "asked once")
        card.press.click()
        self.assertTrue(card.isHidden())
        self.assertEqual(model.calls[-1], ("worlds/steam-id", {"worldId": WORLD, "steamId": ALICE}))
        self.assertTrue(self.card(known=True)[1].isHidden())
        self.assertTrue(self.card(kept=ALICE)[1].isHidden())
        self.assertTrue(self.card(role="player")[1].isHidden())
        model, card, _ = self.card()
        card.hide()
        card.show_for(None)   # the People tab, which says it itself
        model.rights.emit(WORLD, "", "missing", False)
        self.assertTrue(card.isHidden())
        model, card, _ = self.card(role="player", wants=True)
        self.assertEqual((card.isHidden(), card.title.text(), model.calls), (False, own_admin.MADE_ONE, []))

    def notifier(self):
        signal = NS(connect=lambda *_: None)
        self.heard, self.shown = [], []
        social = Panel()
        social.joined_with = lambda *what: self.heard.append(what)
        social.account = lambda: ME
        hosting = NS(changed=signal, completed=signal, join_stage=None, join_target=None, join_id=1, own_steam_id=social.own_steam_id)
        ctx = NS(hosting=None, view=None, preparation=None, social=social)
        note = notify.Notifier(ctx, NS(notifications=True), self.shown.append)
        ctx.hosting = hosting
        return social, hosting, note

    def test_a_join_that_worked_is_told_once(self):
        _social, hosting, note = self.notifier()
        hosting.join_target = JoinTarget(WORLD, "Zzone", "TheIsland", 7777, 27015, remote=True)
        for stage in (JoinStage.IN_GAME, JoinStage.CONNECTED, JoinStage.CONNECTED):
            hosting.join_stage = stage
            note.check_joined()
        self.assertEqual(self.heard, [(WORLD, ALICE, "Zzone", ME)])

    def test_the_notices(self):
        social, _hosting, _note = self.notifier()
        for found, say in (("given", True), ("missing", True), ("other", True), ("missing", False), ("fine", False)):
            social.rights.emit(WORLD, "Zzone", found, say)
        self.assertEqual([note.title for note in self.shown],
                         ["You’re an admin in ARK"] * 2 + ["You joined with another Steam account"])
        self.assertTrue(all("Zzone" in note.body for note in self.shown))
        self.assertNotIn(ALICE, " ".join(f"{note.title} {note.body}" for note in self.shown))


if __name__ == "__main__":
    unittest.main()
