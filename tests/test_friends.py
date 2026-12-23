"""Friends, round 3 step one: the feed (schedule, actions, error words), the page and its tabs, the sidebar
count, request toasts, and the motions (tab switch, toast, a card changing group), with a fake client only."""

import time
import unittest
import uuid
from dataclasses import replace
from types import SimpleNamespace

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from sharever_connect import frame_clock, friends_feed
from sharever_connect.components import NavButton, OneLine, ToastHost, apply_theme
from sharever_connect.device_session import Connection, ConnectionState
from sharever_connect.friends_feed import (FriendsFeed, GENERIC, NOBODY, TOO_MANY, error_text, group_of, grouped,
                                          invite_code, no_match_text, nobody_text, search_query)
from sharever_connect.social import Crew, Friends, Members, Person, Presence, SocialError
from sharever_connect.social_qt import SocialModel

ME, ALEX, BEA, CARL, DANI, EVE = (str(uuid.UUID(int=n)) for n in range(1, 7))
WORLD = str(uuid.UUID(int=50))
WORLD2, WORLD3 = str(uuid.UUID(int=51)), str(uuid.UUID(int=52))
CREW = str(uuid.UUID(int=60))
REQ1, REQ2, REQ3, REQ4 = (str(uuid.UUID(int=n)) for n in range(70, 74))
CODE = "a" * 32


def presence(online=True, activity="", world="", can_join=False, password=False, name="test5"):
    return Presence(online, "", activity, world, name if world else "", bool(world), can_join, password)


def people():
    return (Person(EVE, "eve", "eve", presence=presence(False)),
            Person(ALEX, "Alex", "alex", presence=presence(True, "hosting", WORLD, True)),
            Person(BEA, "bea", "bea", presence=presence(True)),
            Person(DANI, "Dani", "dani", presence=presence(True, "playing")))


class FakeSocialClient:
    """Canned answers; every call recorded. Set ``fail[name]`` to an exception to make that call fail."""

    def __init__(self):
        self.calls = []
        self.fail = {}
        self.state = Friends(people(), (Person(CARL, "Carl", "carl", request_id=REQ1, created_at="2026-12-14T10:00:00Z"),),
                             (Person(BEA, "Bea2", "bea2", request_id=REQ2),))
        self.crew_list = (Crew(CREW, "Friday crew", "owner", (Person(ME, "Me", "me", "owner"),
                                                              Person(ALEX, "Alex", "alex", "member")),
                               ((WORLD, "test5"),)),)
        self.answers = {"account/profile": {"displayName": "Me", "handle": "me", "hostOptOut": False},
                        "social/blocked": {"blocked": [{"userId": CARL, "displayName": "Carl", "handle": "carl"}]},
                        "social/search": {"players": [{"userId": CARL, "displayName": "Carl", "handle": "carl"}]},
                        "social/friend-remove": {"ok": True}, "social/block": {"ok": True},
                        "social/unblock": {"ok": True}, "crews/invite": {"inviteCode": CODE},
                        "crews/create": {"crewId": CREW}, "crews/leave": {"ok": True}, "crews/kick": {"ok": True},
                        "worlds/list": {"worlds": []}}

    def _call(self, name, *args):
        self.calls.append((name, *args))
        if name in self.fail:
            raise self.fail[name]

    def friends(self):
        self._call("friends")
        return self.state

    def crews(self):
        self._call("crews")
        return self.crew_list

    def request_friend(self, handle):
        self._call("request_friend", handle)
        return REQ3

    def respond(self, request_id, accept):
        self._call("respond", request_id, accept)

    def join_crew(self, code):
        self._call("join_crew", code)
        return CREW, "Friday crew"

    def invite(self, world_id, user_id):
        self._call("invite", world_id, user_id)

    member_lists = {}

    def members(self, world_id):
        self._call("members", world_id)
        found = self.member_lists.get(world_id)
        if isinstance(found, Exception):
            raise found
        return Members("friends", "", "", tuple(Person(u, u[-2:], "") for u in found or ()))

    def set_host_opt_out(self, value):
        self._call("set_host_opt_out", value)
        return value

    def parity(self, path, body=None):
        self._call("parity", path, body)
        if ("parity", path) in self.fail:
            raise self.fail[("parity", path)]
        if path not in self.answers:   # the rest of Connect asks too (worlds/list): nothing there
            raise SocialError("not_found", 404)
        return self.answers[path]


def session(minor=8, state=ConnectionState.CONNECTED):
    return SimpleNamespace(connection=Connection(state, "Linked."), site_minor=minor, crew_replicas=True,
                           app_parity=True)


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def tearDown(self):
        import gc
        gc.collect()

    def make_feed(self, minor=8, state=ConnectionState.CONNECTED, client=None):
        self.fake = client or FakeSocialClient()
        self.clock = [1000.0]
        self.social = SocialModel(self.fake, session(minor, state), now=lambda: self.clock[0])
        self.addCleanup(self.social.close)
        self.feed = FriendsFeed(self.social, now=lambda: self.clock[0])
        return self.feed

    def settle(self, timeout=5, idle=True):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if not self.social.busy and not self.feed.reading:
                self.app.processEvents()
                # what waits for a motion to end (frame_clock.when_idle) has run too
                if not self.social.busy and not self.feed.reading and not (idle and frame_clock.clock().waiting):
                    break
            time.sleep(0.005)
        self.app.sendPostedEvents(None, 0)
        self.app.processEvents()

    def names(self):
        return [call[0] if call[0] != "parity" else call[1] for call in self.fake.calls]


class DataTests(Case):
    def test_grouping_and_ordering(self):
        groups = grouped(people())
        self.assertEqual([p.label for p in groups["game"]], ["Alex", "Dani"])
        self.assertEqual([p.label for p in groups["online"]], ["bea"])
        self.assertEqual([p.label for p in groups["offline"]], ["eve"])
        self.assertEqual(group_of(Person(ME, "x", presence=None)), "offline")
        self.assertEqual([p.label for p in grouped(people(), "DAN")["game"]], ["Dani"])
        self.assertEqual(sum(len(v) for v in grouped(people(), "nobody").values()), 0)

    def test_playing_without_a_world_shows_playing_and_no_join(self):
        from sharever_connect.views.friends import status_text
        dani = people()[3]
        self.assertEqual(status_text(dani), "Playing")
        self.assertEqual(status_text(people()[0]), "Offline")   # no last seen
        self.assertFalse(dani.presence.can_join)

    def test_invite_code_validation(self):
        self.assertEqual(invite_code(" " + "AB" * 16 + " "), "ab" * 16)
        for bad in ("", "a" * 31, "a" * 33, "g" * 32, "a" * 16 + "-" + "a" * 15):
            self.assertIsNone(invite_code(bad), bad)

    def test_search_only_for_possible_usernames(self):
        self.assertEqual(search_query(" Levi_7 "), "levi_7")
        for bad in ("le", "a" * 21, "levi 7", "lévi", "le-vi"):
            self.assertIsNone(search_query(bad), bad)

    def test_nobody_found_and_no_match_copy(self):
        self.assertEqual(nobody_text("Levi77"), "Nobody has the username “Levi77”. Check the spelling, or ask your "
                                                "friend to copy it from their Friends page.")
        self.assertEqual(no_match_text("lev"), "No username starts with “lev”")
        self.assertEqual(error_text("not_found", "send"), NOBODY)

    def test_error_words(self):
        cases = {("forbidden", "send"): "Choose your own username first.",
                 ("conflict", "send"): "Your friends list is full (300).",
                 ("already_friends", "send"): "You’re already friends.",
                 ("rate_limited", "send"): "Too many tries. Try again in a minute, or tomorrow.",
                 ("not_found", "respond"): "That request is no longer there.",
                 ("not_found", "join_crew"): "That code doesn’t match a crew.",
                 ("conflict", "join_crew"): "The crew is full, or you’re already in 30 crews.",
                 ("expired", "join_crew"): "That invite code has expired. Ask the crew’s owner for a new one.",
                 ("forbidden", "leave_crew"): "The owner can’t leave; delete the crew instead.",
                 ("rate_limited", "block"): TOO_MANY, ("unauthorized", "remove"): "This PC is no longer linked.",
                 ("server_error", "remove"): GENERIC, ("network", "invite"): GENERIC}
        for (code, action), words in cases.items():
            self.assertEqual(error_text(code, action), words, (code, action))
        for words in cases.values():
            self.assertNotIn("instantly", words.lower())
            self.assertNotIn("block", words.lower().replace("unblock", ""))   # never hints at blocking


class FeedTests(Case):
    def test_reads_friends_then_crews_on_their_own_schedule(self):
        feed = self.make_feed()
        feed.tick()
        self.settle()
        self.assertEqual(self.names(), ["friends", "crews"])   # one after the other, never at once
        self.assertTrue(feed.loaded)
        feed.tick()
        self.settle()
        self.assertEqual(len(self.fake.calls), 2)          # nothing due
        self.clock[0] += friends_feed.FRIENDS_EVERY
        feed.tick()
        self.settle()
        self.assertEqual(self.names()[-1], "friends")     # 30 s while the page is away
        feed.set_visible(True)
        self.settle()
        self.assertIn("account/profile", self.names())
        before = len(self.fake.calls)
        self.clock[0] += friends_feed.FRIENDS_VISIBLE_EVERY
        feed.tick()
        self.settle()
        self.assertEqual(self.names()[before:], ["friends"])   # 10 s while the page is on screen
        self.clock[0] += friends_feed.CREWS_EVERY
        feed.tick()
        self.settle()
        feed.tick()
        self.settle()
        self.assertEqual(self.names()[-2:], ["friends", "crews"])

    def test_nothing_is_read_while_gated(self):
        for minor, state in ((3, ConnectionState.CONNECTED), (8, ConnectionState.LOST)):
            feed = self.make_feed(minor, state)
            self.assertFalse(feed.tick())
            self.settle()
            self.assertEqual(self.fake.calls, [])
            self.assertTrue(feed.gate())

    def test_rate_limited_backs_off_and_keeps_the_list(self):
        feed = self.make_feed()
        feed.tick()
        self.settle()
        self.fake.fail["friends"] = SocialError("rate_limited", 429)
        self.clock[0] += 30
        feed.tick()
        self.settle()
        self.assertEqual(feed.interval, 60)                 # 30 doubled, capped at 60
        self.assertEqual(len(feed.friends.friends), 4)      # the last good list stays
        self.assertEqual(feed.error, "")
        self.assertEqual(feed.age_text(), "Updated 30 s ago")
        self.clock[0] += 30
        feed.tick()
        self.settle()
        self.assertEqual(self.names().count("friends"), 2)  # not due yet
        del self.fake.fail["friends"]
        self.clock[0] += 31
        feed.tick()
        self.settle()
        self.assertIsNone(feed.interval)

    def test_badge_counts_unseen_requests_and_clears_on_the_requests_tab(self):
        feed = self.make_feed()
        self.assertEqual(feed.badge(), 0)
        feed.tick()
        self.settle()
        self.assertEqual(feed.badge(), 1)
        feed.mark_seen()
        self.assertEqual(feed.badge(), 0)

    def test_seen_requests_are_remembered_across_restarts(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        folder = Path(self.enterContext(TemporaryDirectory()))
        feed = self.make_feed()
        feed.seen_path = folder / "seen.json"
        feed.tick()
        self.settle()
        feed.mark_seen()
        again = FriendsFeed(self.social, seen_path=folder / "seen.json")
        self.assertEqual(again.seen, {REQ1})

    def test_only_new_requests_toast_and_never_twice(self):
        feed = self.make_feed()
        arrived = []
        feed.arrived.connect(arrived.append)
        feed.tick()
        self.settle()
        self.assertEqual(arrived, [])                        # already waiting at the first read: the count only
        new = Person(DANI, "Dani", "dani", request_id=REQ4)
        self.fake.state = replace(self.fake.state, incoming=self.fake.state.incoming + (new,))
        for _ in range(2):
            self.clock[0] += 60
            feed.tick()
            self.settle()
        self.assertEqual([p.request_id for p in arrived], [REQ4])

    def action(self, run):
        feed = self.make_feed()
        feed.tick()
        self.settle()
        feed.tick()
        self.settle()
        self.fake.calls.clear()
        seen = []
        run(feed, lambda *args: seen.append(args))
        self.settle()
        self.settle()
        return seen

    def test_a_request_is_answered_once_however_often_it_is_answered(self):
        feed = self.make_feed()
        feed.tick()
        self.settle()
        carl = Person(CARL, "Carl", "carl", request_id=REQ1)
        seen = []
        self.assertTrue(feed.respond(carl, True, lambda *a: seen.append(a)))
        self.assertFalse(feed.respond(carl, True, lambda *a: seen.append(a)), "Accept on the toast too: dropped")
        self.assertFalse(feed.respond(carl, False, lambda *a: seen.append(a)), "Decline right after: dropped")
        self.settle()
        self.settle()
        self.assertEqual([call for call in self.fake.calls if call[0] == "respond"], [("respond", REQ1, True)])
        self.assertEqual(len(seen), 1)
        self.assertIsNone(seen[0][1])
        self.assertTrue(feed.respond(carl, False, lambda *a: None), "once back, a new answer can go")
        self.settle()

    def test_each_action_calls_the_right_method_and_reads_again(self):
        alex = people()[1]
        crew = FakeSocialClient().crew_list[0]
        carl = Person(CARL, "Carl", "carl", request_id=REQ1)
        cases = {
            "respond": (lambda f, cb: f.respond(carl, True, cb), ("respond", REQ1, True)),
            "cancel": (lambda f, cb: f.cancel_request(carl, cb), ("parity", "social/friend-remove", {"userId": CARL})),
            "remove": (lambda f, cb: f.remove_friend(alex, cb), ("parity", "social/friend-remove", {"userId": ALEX})),
            "block": (lambda f, cb: f.block(alex, cb), ("parity", "social/block", {"userId": ALEX})),
            "unblock": (lambda f, cb: f.unblock(alex, cb), ("parity", "social/unblock", {"userId": ALEX})),
            "invite": (lambda f, cb: f.invite_to_world(WORLD, alex, cb), ("invite", WORLD, ALEX)),
            "create": (lambda f, cb: f.create_crew(" Night ", cb), ("parity", "crews/create", {"name": "Night"})),
            "join": (lambda f, cb: f.join_crew("A" * 32, cb), ("join_crew", "a" * 32)),
            "leave": (lambda f, cb: f.leave_crew(crew, cb), ("parity", "crews/leave", {"crewId": CREW})),
            "kick": (lambda f, cb: f.kick(crew, alex, cb), ("parity", "crews/kick", {"crewId": CREW, "userId": ALEX})),
            "send": (lambda f, cb: f.send_request("carl", cb), ("request_friend", "carl")),
        }
        for name, (run, call) in cases.items():
            with self.subTest(name):
                seen = self.action(run)
                self.assertEqual(self.fake.calls[0], call)
                self.assertIn(("friends",), self.fake.calls[1:], "friends are read again")
                self.assertTrue(seen and seen[0][1] is None, seen)
                if name in ("create", "join", "leave", "kick"):
                    self.assertIn(("crews",), self.fake.calls[1:], "crews are read again after a crew action")

    def test_block_and_unblock_read_the_blocked_list(self):
        self.action(lambda f, cb: f.block(people()[1], cb))
        self.assertIn("social/blocked", self.names())

    def test_send_says_where_the_person_landed(self):
        seen = self.action(lambda f, cb: f.send_request("carl", cb))
        self.assertEqual(seen[0][0], "outgoing")
        seen = self.action(lambda f, cb: f.send_request("alex", cb))
        self.assertEqual(seen[0][0], "friends")

    def test_errors_never_raise_and_use_calm_words(self):
        for failure, words in ((SocialError("server_error", 500), GENERIC), (RuntimeError("boom"), GENERIC),
                               (SocialError("not_found", 404), "That request is no longer there.")):
            with self.subTest(failure=type(failure).__name__):
                def run(feed, callback):
                    self.fake.fail["respond"] = failure
                    feed.respond(Person(CARL, "Carl", request_id=REQ1), False, callback)
                seen = self.action(run)
                self.assertEqual(seen[0][1], words)
                self.assertIn(("friends",), self.fake.calls[1:])
        seen = self.action(lambda f, cb: (self.fake.fail.__setitem__("request_friend", SocialError("not_found")),
                                          f.send_request("levi77", cb)))
        self.assertEqual(seen[0][2], "not_found")

    def test_a_crew_code_is_asked_for_owners_only(self):
        crew = FakeSocialClient().crew_list[0]
        seen = self.action(lambda f, cb: f.crew_code(crew, cb))
        self.assertEqual(seen[0][0], CODE)
        feed = self.make_feed()
        self.assertFalse(feed.crew_code(replace(crew, role="member"), lambda *a: None))
        self.assertEqual(self.fake.calls, [])

    def test_invalid_codes_and_names_call_nothing(self):
        feed = self.make_feed()
        self.assertFalse(feed.join_crew("not a code", lambda *a: None))
        self.assertFalse(feed.create_crew("   ", lambda *a: None))
        self.assertFalse(feed.search("le", lambda *a: None))
        self.settle()
        self.assertEqual(self.fake.calls, [])

    def test_search_returns_at_most_eight(self):
        feed = self.make_feed()
        self.fake.answers["social/search"] = {"players": [
            {"userId": str(uuid.UUID(int=100 + n)), "handle": f"levi{n}", "isFriend": n == 0,
             "pending": "outgoing" if n == 1 else None} for n in range(12)]}
        seen = []
        feed.search("levi", lambda players, error: seen.append(players))
        self.settle()
        self.assertEqual(len(seen[0]), 8)
        self.assertTrue(seen[0][0]["isFriend"])
        self.assertEqual(seen[0][1]["pending"], "outgoing")
        self.assertEqual(self.fake.calls[0], ("parity", "social/search", {"query": "levi"}))

    def test_the_can_host_switch_rests_between_changes(self):
        feed = self.make_feed()
        seen = []
        self.assertTrue(feed.set_can_host(False, lambda *a: seen.append(a)))
        self.assertFalse(feed.set_can_host(True, lambda *a: None))   # within 6 s
        self.settle()
        self.assertEqual([c for c in self.fake.calls if c[0] == "set_host_opt_out"], [("set_host_opt_out", True)])
        self.assertTrue(feed.host_opt_out())
        self.clock[0] += friends_feed.HOST_SWITCH_HOLD
        self.assertTrue(feed.set_can_host(True, lambda *a: None))


class BadgeTests(Case):
    def test_badge_pops_in_changes_and_hides_at_zero(self):
        nav = NavButton("Friends", lambda: None)
        nav.resize(256, 50)
        self.assertEqual(nav.pop.value, 0.0)
        nav.set_count(1)
        nav.pop.finish()
        self.assertEqual((nav.count, nav.pop.value), (1, 1.0))
        nav.set_count(3)
        self.assertEqual((nav.old_count, nav.shown_count), (1, 3))
        nav.grab()
        nav.set_count(0)
        self.assertEqual(nav.pop.value, 0.0)
        self.assertEqual(nav.accessibleName(), "Friends")
        nav.set_count(2)
        self.assertEqual(nav.accessibleName(), "Friends, 2 new")
        from sharever_connect.components import BADGE_POP_MS, BADGE_SWAP_MS
        self.assertEqual((BADGE_POP_MS, BADGE_SWAP_MS), (220, 120))


class ScreenTests(Case):
    def make_window(self, minor=8, state=ConnectionState.CONNECTED, client=None):
        from tests.test_ui import IDLE, ScreenTests as Screens
        self.fake = client or FakeSocialClient()
        self.social = SocialModel(self.fake, session(minor, state))
        self.addCleanup(self.social.close)
        self.screens = Screens("run")
        self.screens.app = self.app
        self.addCleanup(self.screens.doCleanups)
        window = self.screens.make(IDLE, social=self.social)
        self.feed = window.friends_feed
        self.feed.stop()
        self.toasts = []
        window.ctx.toast = lambda *args, **kwargs: self.toasts.append((args, kwargs))
        window.guide.close_guide()
        return window

    def open_friends(self, window):
        from sharever_connect.views.common import FRIENDS
        window.open_view(FRIENDS)
        window.page_enter.tween.finish()
        self.feed.tick()
        self.settle()
        for _ in range(3):
            self.feed.tick()
            self.settle()
        return window.views[FRIENDS]

    def buttons(self, widget, text):
        return [b for b in widget.findChildren(QPushButton) if b.isVisibleTo(widget) and b.text() == text]

    def test_page_groups_counts_and_header(self):
        window = self.make_window()
        view = self.open_friends(window)
        self.assertEqual(view.eyebrow.text(), "3 OF 4 ONLINE")
        self.assertEqual([view.tabs.tabs[k].text() for k in ("friends", "requests", "crews", "blocked")],
                         ["Friends · 4", "Requests · 1", "Crews · 1", "Blocked"])
        captions = [c.text() for c in view.board.captions.values() if not c.isHidden()]
        self.assertEqual(captions, ["IN A GAME · 2", "ONLINE · 1", "OFFLINE · 1"])
        alex = view.board.cards[ALEX]
        self.assertTrue(alex.join.isVisibleTo(alex))
        self.assertEqual(alex.join.text(), "Join test5")
        self.assertFalse(view.board.cards[DANI].join.isVisibleTo(view.board.cards[DANI]))
        self.assertTrue(alex.crew.isVisibleTo(alex))                 # in your crew
        self.assertFalse(view.board.cards[BEA].crew.isVisibleTo(view.board.cards[BEA]))
        self.assertTrue(view.copy_name.isVisibleTo(view))
        self.assertEqual(window.nav[7].count, 1)

    def test_gate_states_are_calm(self):
        for minor, state, words in ((3, ConnectionState.CONNECTED, "newer sharever.app"),
                                    (8, ConnectionState.LOST, "Sign in")):
            with self.subTest(words):
                window = self.make_window(minor, state)
                view = self.open_friends(window)
                self.assertIn(words, view.quiet_text.text())
                self.assertFalse(view.friends_panel.isVisibleTo(view))
                self.assertEqual(self.fake.calls, [])

    def test_filter_finds_a_friend_locally(self):
        window = self.make_window()
        view = self.open_friends(window)
        calls = len(self.fake.calls)
        view.filter.setText("dan")
        self.assertEqual(set(view.board.cards), {DANI})
        self.assertFalse(view.add_typed.isVisibleTo(view))
        view.filter.setText("zzz")
        self.assertTrue(view.no_match.isVisibleTo(view))
        self.assertEqual(len(self.fake.calls), calls)
        self.assertTrue(view.add_typed.isVisibleTo(view))
        view.add_typed.click()
        self.assertEqual(view.add_dialog.field.text(), "zzz", "the name goes along to Add friend")
        view.add_dialog.close()

    def test_requests_tab_flags_and_seen(self):
        window = self.make_window()
        view = self.open_friends(window)
        view.show_tab("requests")
        self.app.processEvents()
        panel = view.requests_panel
        self.assertEqual(len(self.buttons(panel, "Accept")), 1)
        self.assertEqual(len(self.buttons(panel, "Cancel request")), 1)   # CAN_CANCEL_REQUEST
        self.assertTrue(any("Waiting for an answer" in w.text() for w in panel.findChildren(OneLine)))
        self.assertFalse(any("declined" in w.text().lower() for w in panel.findChildren(OneLine)))
        self.assertEqual(window.nav[7].count, 0)                          # seen on the Requests tab

    def test_friend_menu_has_no_report_or_crew_invite(self):
        window = self.make_window()
        view = self.open_friends(window)
        card_ = view.board.cards[BEA]
        card_.fill_menu()
        words = [a.text() for a in card_.menu.actions() if a.text()]
        self.assertEqual(words, ["Copy Friday crew invite code", "Remove friend…", "Block…"])
        self.assertFalse(friends_feed.CAN_REPORT)

    def test_crews_and_blocked_tabs(self):
        window = self.make_window()
        view = self.open_friends(window)
        view.show_tab("crews")
        self.app.processEvents()
        self.assertEqual(len(self.buttons(view.crews_panel, "Copy invite code")), 1)
        self.assertTrue(hasattr(view, "host_switch") and view.host_switch.isChecked())
        view.show_tab("blocked")
        self.settle()
        self.app.processEvents()
        self.assertEqual(len(self.buttons(view.blocked_panel, "Unblock")), 1)
        self.assertEqual(view.tabs.tabs["blocked"].text(), "Blocked · 1")

    def test_no_friends_yet(self):
        client = FakeSocialClient()
        client.state = Friends()
        window = self.make_window(client=client)
        view = self.open_friends(window)
        self.assertEqual(view.eyebrow.text(), "NO FRIENDS YET")
        self.assertTrue(view.empty.isVisibleTo(view))
        self.assertFalse(view.filter.isVisibleTo(view), "nobody to look through: no search box")
        self.assertFalse(view.board.isVisibleTo(view))
        self.assertEqual(view.tabs.tabs["friends"].text(), "Friends")
        window.grab()

    def test_long_names_elide(self):
        client = FakeSocialClient()
        client.state = Friends((Person(ALEX, "A" + "very long name " * 12, "x", presence=presence(True)),))
        window = self.make_window(client=client)
        window.resize(800, 600)
        view = self.open_friends(window)
        self.app.processEvents()
        name = view.board.cards[ALEX].name
        self.assertTrue(name.shown_text().endswith("…"))
        self.assertTrue(name.toolTip())

    def test_layout_at_800_and_2560(self):
        from sharever_connect.views.common import FRIENDS
        window = self.make_window()
        for size, columns in (((800, 600), 1), ((2560, 1440), 2)):
            with self.subTest(size=size):
                window.resize(*size)
                view = self.open_friends(window)
                self.app.processEvents()
                scroll = window.stack.currentWidget()
                self.assertLessEqual(scroll.widget().width(), scroll.viewport().width() + 1)
                self.assertEqual(view.board.columns(), columns)
                cards = list(view.board.cards.values())
                for card_ in cards:
                    self.assertLessEqual(card_.geometry().right(), view.board.width())
                window.grab()
        self.assertIs(window.views[FRIENDS], view)

    def test_add_friend_search_and_send(self):
        window = self.make_window()
        view = self.open_friends(window)
        dialog = view.open_add_friend()
        self.addCleanup(dialog.close)
        dialog.field.setText("ca")
        self.assertFalse(dialog.search())                     # under three letters: nothing is called
        dialog.field.setText("car")
        dialog.search()
        self.settle()
        send, = self.buttons(dialog, "Send request")
        send.click()
        self.settle()
        self.settle()
        self.assertIn(("request_friend", "carl"), self.fake.calls)
        self.assertIn("Request sent to Carl.", [t[0][0] for t in self.toasts])
        self.fake.answers["social/search"] = {"players": []}
        dialog.field.setText("levi77")
        dialog.search()
        self.settle()
        self.assertEqual(dialog.note.text(), "No username starts with “levi77”")

    def test_forbidden_send_offers_choosing_a_username(self):
        window = self.make_window()
        view = self.open_friends(window)
        dialog = view.open_add_friend()
        self.addCleanup(dialog.close)
        self.fake.fail["request_friend"] = SocialError("forbidden", 403)
        dialog.field.setText("carl")
        dialog.search()
        self.settle()
        self.buttons(dialog, "Send request")[0].click()
        self.settle()
        self.assertEqual(dialog.note.text(), "Choose your own username first.")
        self.assertTrue(dialog.fix.isVisibleTo(dialog))


class MenuAndRowTests(Case):
    make_window = ScreenTests.make_window
    open_friends = ScreenTests.open_friends
    buttons = ScreenTests.buttons
    settle = ScreenTests.settle

    def with_worlds(self, window, lists):
        from sharever_connect.views.common import WORLDS
        window.views[WORLDS].web.worlds = [{"worldId": WORLD, "name": "test5", "role": "owner"},
                                           {"worldId": WORLD2, "name": "Test3", "role": "admin"},
                                           {"worldId": WORLD3, "name": "Their world", "role": "player"}]
        self.fake.member_lists = lists

    def menu_rows(self, menu):
        from PySide6.QtWidgets import QWidgetAction
        rows = []
        for action in menu.actions():
            if isinstance(action, QWidgetAction):
                rows.append(("caption", action.defaultWidget().text))
            elif action.isSeparator():
                rows.append(("-",))
            else:
                rows.append((action.text(), action.isEnabled(), action.property("rightText") or ""))
        return rows

    def test_menu_caption_says_what_you_share(self):
        window = self.make_window()
        view = self.open_friends(window)
        self.with_worlds(window, {WORLD: (ME, ALEX), WORLD2: (ME,), WORLD3: (DANI, ME)})
        card_ = view.board.cards[ALEX]
        card_.fill_menu()                                   # lists not loaded yet: no caption
        self.assertNotIn("caption", [r[0] for r in self.menu_rows(card_.menu)])
        self.settle()
        card_.fill_menu()
        rows = self.menu_rows(card_.menu)
        self.assertEqual(rows[:3], [("caption", "You share test5"), ("-",), ("Invite to a world", True, "›")])
        self.assertIn(("Friday crew", False, "Crew member"), rows)    # Alex is in your crew
        self.assertIn("You share test5", card_.menu.accessibleName())
        caption = card_.menu.actions()[0].defaultWidget()
        self.assertEqual(caption.height() or caption.maximumHeight(), 36)
        from PySide6.QtCore import Qt
        self.assertEqual(caption.focusPolicy(), Qt.FocusPolicy.NoFocus)
        dani = view.board.cards[DANI]
        dani.fill_menu()
        self.assertEqual(self.menu_rows(dani.menu)[0], ("caption", "You share Their world"))   # you're in theirs
        bea = view.board.cards[BEA]
        bea.fill_menu()
        self.assertEqual(self.menu_rows(bea.menu)[0], ("caption", "No shared world yet"))
        calls = [c for c in self.fake.calls if c[0] == "members"]
        self.assertEqual(len(calls), 3)                     # once per world, not per friend

    def test_two_worlds_and_a_list_that_failed(self):
        window = self.make_window()
        view = self.open_friends(window)
        self.with_worlds(window, {WORLD: (ALEX,), WORLD2: (ALEX,), WORLD3: SocialError("forbidden", 403)})
        view.read_members()
        self.settle()
        alex, bea = view.board.cards[ALEX], view.board.cards[BEA]
        alex.fill_menu()
        bea.fill_menu()
        self.assertEqual(self.menu_rows(alex.menu)[0], ("caption", "You share 2 worlds"))
        self.assertNotIn("caption", [r[0] for r in self.menu_rows(bea.menu)])   # no guessing "none"

    def test_invite_submenu_marks_worlds_they_are_in(self):
        window = self.make_window()
        view = self.open_friends(window)
        self.with_worlds(window, {WORLD: (ALEX,), WORLD2: (), WORLD3: ()})
        view.read_members()
        self.settle()
        card_ = view.board.cards[ALEX]
        view.invite_menu(card_.person, card_.more, view.my_worlds())
        menu = view.world_menu
        self.addCleanup(menu.hide_now)
        rows = self.menu_rows(menu)
        self.assertEqual(rows, [("test5", False, "Already in"), ("Test3", True, ""), ("-",),
                                ("caption", "They can join only the worlds you invite them to.")])

    def test_rows_show_the_username_and_no_dots_for_non_friends(self):
        from sharever_connect.views.friends import Avatar
        window = self.make_window()
        view = self.open_friends(window)
        view.show_tab("requests")
        self.app.processEvents()
        lines = [w.text() for w in view.requests_panel.findChildren(OneLine)]
        self.assertTrue(any(line.startswith("carl · Sent") for line in lines), lines)
        self.assertTrue(any(line.startswith("bea2 · Sent") and line.endswith("Waiting for an answer") for line in lines))
        self.assertTrue(all(a.online is None for a in view.requests_panel.findChildren(Avatar)))
        view.show_tab("blocked")
        self.settle()
        self.app.processEvents()
        self.assertIn("carl · Blocked", [w.text() for w in view.blocked_panel.findChildren(OneLine)])
        self.assertTrue(all(a.online is None for a in view.blocked_panel.findChildren(Avatar)))
        dialog = view.open_add_friend()
        self.addCleanup(dialog.close)
        dialog.field.setText("carl")
        dialog.search()
        self.settle()
        self.assertIn("carl", [w.text() for w in dialog.findChildren(OneLine)])
        self.assertTrue(all(a.online is None for a in dialog.findChildren(Avatar)))
        from sharever_connect.views.friends import request_toast
        incoming = replace(self.feed.friends.incoming[0], presence=presence(True))
        request_toast(window.ctx, self.feed, incoming)
        args, options = self.toasts[-1]
        self.assertEqual(args[:2], ("Carl wants to be your friend", "carl"))
        self.assertIsNone(options["tile"].online)

    def test_cancel_request_fades_the_row_out_without_asking(self):
        from sharever_connect.views import friends as page
        window = self.make_window()
        view = self.open_friends(window)
        view.show_tab("requests")
        self.app.processEvents()
        asked = []
        view.confirm = lambda *args: asked.append(args) or True
        captions = lambda: [w.text() for w in view.requests_panel.findChildren(page.QLabel) if "SENT BY YOU" in w.text()]
        self.assertEqual(captions(), ["SENT BY YOU · 1"])
        self.buttons(view.requests_panel, "Cancel request")[0].click()
        self.settle(idle=False)   # the answer is in; the page redraws once the fade has ended
        self.assertIn(("parity", "social/friend-remove", {"userId": BEA}), self.fake.calls)
        row = view.sent_rows[REQ2]
        self.assertEqual(row.fade.animation.duration(), page.CANCEL_FADE_MS)
        row.fade.finish()
        self.settle()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()
        self.assertEqual(asked, [])
        self.assertEqual(captions(), [])                    # the row is gone and the count with it
        self.assertEqual(len(self.buttons(view.requests_panel, "Cancel request")), 0)


class SharedPartsTests(Case):
    make_window = ScreenTests.make_window
    open_friends = ScreenTests.open_friends
    buttons = ScreenTests.buttons
    settle = ScreenTests.settle

    def test_other_dialogs_and_toasts_keep_their_parts(self):
        from PySide6.QtWidgets import QWidget
        from sharever_connect.components import Dialog
        for args in (dict(confirm="OK"), dict(confirm="Delete world", destructive=True),
                     dict(confirm="Close", cancel=None)):
            box = Dialog(None, "Title", "Detail", **args)
            self.addCleanup(box.deleteLater)
            self.assertIsNone(box.close_x)
            self.assertIsNotNone(box.footer)
            self.assertFalse(box.confirm_button.isHidden())
        area = QWidget()
        area.resize(1200, 800)
        area.show()
        self.addCleanup(area.close)
        toast = ToastHost(area).show("x", "y", "info", [("Accept", lambda: None), ("Decline", lambda: None)], 8000)
        self.assertEqual([b.property("kind") for b in toast.actions], ["secondary", "ghost"])

    def test_add_friend_has_a_header_close_esc_and_only_its_field_takes_focus(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeyEvent
        window = self.make_window()
        view = self.open_friends(window)
        dialog = view.open_add_friend()
        self.addCleanup(dialog.close)
        self.assertEqual((dialog.close_x.width(), dialog.close_x.toolTip()), (32, "Close"))
        self.assertTrue(dialog.confirm_button.isHidden())                     # no Close button below
        self.assertEqual(self.buttons(dialog, "Close"), [])
        self.assertTrue(hasattr(dialog, "tile"))
        dialog.field.setText("carl")
        dialog.search()
        self.settle()
        self.app.processEvents()
        # Mouse first (the owner, build11): Tab never leaves the field for a button, and no button shows a ring.
        for name in ("Send request", "Copy"):
            self.assertEqual(self.buttons(dialog, name)[0].focusPolicy(), Qt.FocusPolicy.NoFocus, name)
        self.assertEqual(dialog.close_x.focusPolicy(), Qt.FocusPolicy.NoFocus)
        focusable = [w for w in dialog.findChildren(QWidget) if w.isVisibleTo(dialog)
                     and w.focusPolicy() & Qt.FocusPolicy.TabFocus]
        self.assertEqual(focusable, [dialog.field])
        QApplication.sendEvent(dialog, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())                                   # Esc closes
        again = view.open_add_friend()
        self.addCleanup(again.close)
        again.close_x.click()
        self.app.processEvents()
        self.assertFalse(again.isVisible())                                    # and so does ×

    def test_request_toast_accept_is_the_primary_button(self):
        from PySide6.QtWidgets import QWidget
        from sharever_connect.views.friends import request_toast
        window = self.make_window()
        self.open_friends(window)
        area = QWidget()
        area.resize(1200, 800)
        area.show()
        self.addCleanup(area.close)
        host = ToastHost(area)
        window.ctx.toast = lambda *args, **kwargs: host.show(*args, **kwargs)
        toast = request_toast(window.ctx, self.feed, self.feed.friends.incoming[0])
        self.assertEqual([(b.text(), b.property("kind")) for b in toast.actions],
                         [("Accept", "primary"), ("Decline", "ghost")])


class HandleCaseTests(Case):
    make_window = ScreenTests.make_window
    open_friends = ScreenTests.open_friends
    buttons = ScreenTests.buttons
    settle = ScreenTests.settle

    def test_usernames_show_exactly_as_sent_and_copy_my_username_copies_the_handle(self):
        from sharever_connect.views import friends as page
        client = FakeSocialClient()
        client.state = Friends(people(), (Person(CARL, "Marci", "marci_22", request_id=REQ1,
                                                 created_at="2026-12-14T10:00:00Z"),),
                               (Person(EVE + "", "Zoli", "zoli_x", request_id=REQ2),))
        client.answers["account/profile"] = {"displayName": "Mazsolka", "handle": "mazsolka1234", "hostOptOut": False}
        client.answers["social/blocked"] = {"blocked": [{"userId": CARL, "displayName": "Zoli", "handle": "zoli_x"}]}
        client.answers["social/search"] = {"players": [{"userId": CARL, "displayName": "Levi", "handle": "levi7"}]}
        window = self.make_window(client=client)
        view = self.open_friends(window)
        view.show_tab("requests")
        self.app.processEvents()
        lines = [w.text() for w in view.requests_panel.findChildren(OneLine)]
        self.assertTrue(any(line.startswith("marci_22 · Sent") for line in lines), lines)
        self.assertTrue(any(line.startswith("zoli_x · Sent") for line in lines), lines)
        view.show_tab("blocked")
        self.settle()
        self.app.processEvents()
        self.assertIn("zoli_x · Blocked", [w.text() for w in view.blocked_panel.findChildren(OneLine)])
        dialog = view.open_add_friend()
        self.addCleanup(dialog.close)
        dialog.field.setText("Levi")                      # typed with a capital: searched as typed, lowercased
        dialog.search()
        self.settle()
        shown = [w.text() for w in dialog.findChildren(OneLine)]
        self.assertIn("levi7", shown)
        self.assertIn("mazsolka1234", shown)              # your own username, as the site sent it
        self.assertIn(("parity", "social/search", {"query": "levi"}), [c[:3] for c in self.fake.calls])
        page.request_toast(window.ctx, self.feed, self.feed.friends.incoming[0])
        self.assertEqual(self.toasts[-1][0][1], "marci_22")
        copied = []
        original = page.copy_text
        page.copy_text = copied.append
        self.addCleanup(setattr, page, "copy_text", original)
        view.copy_username()
        self.assertEqual(copied, ["mazsolka1234"])        # the handle, never the display name


class PrepareTests(Case):
    make_window = ScreenTests.make_window
    settle = ScreenTests.settle

    def test_the_page_is_built_ahead_and_shown_as_is(self):
        from PySide6.QtCore import QEvent
        from sharever_connect.views.common import FRIENDS, HOME
        window = self.make_window()
        self.feed.tick()
        self.settle()
        self.feed.tick()
        self.settle()
        view = window.views[FRIENDS]
        window.open_view(HOME)
        window.page_enter.tween.finish()
        nav = window.nav[FRIENDS]
        QApplication.sendEvent(nav, QEvent(QEvent.Type.Enter))
        self.assertTrue(window.friends_prepare.isActive())          # 120 ms after the pointer arrives
        window.friends_prepare.stop()
        window.friends_prepare.timeout.emit()
        from sharever_connect.frame_clock import clock
        clock().run_waiting()
        self.app.processEvents()
        self.assertTrue(getattr(view, "prepared_at", None))
        cards = dict(view.board.cards)
        crews = view.crews_panel.findChildren(QPushButton)
        self.assertTrue(cards)
        window.open_view(FRIENDS)
        self.assertEqual(view.board.cards, cards)                 # the same cards: nothing built again
        self.assertEqual(view.crews_panel.findChildren(QPushButton), crews)
        QApplication.sendEvent(nav, QEvent(QEvent.Type.Leave))
        self.assertFalse(view.prepare())                          # on screen: nothing to prepare


class SharedWorldTests(Case):
    def test_caption_words(self):
        from sharever_connect.views.friends import shared_text, with_handle
        self.assertIsNone(shared_text(None))
        self.assertEqual(shared_text((["test5"], True)), "You share test5")
        self.assertEqual(shared_text((["a", "b"], False)), "You share 2 worlds")
        self.assertEqual(shared_text(([""], True)), "You share a world")
        self.assertEqual(shared_text(([], True)), "No shared world yet")
        self.assertIsNone(shared_text(([], False)))        # a list couldn't be read: never "none" on a guess
        person = Person(CARL, "Carl", "carl")
        self.assertEqual(with_handle(person, "Sent 5 minutes ago"), "carl · Sent 5 minutes ago")
        self.assertEqual(with_handle(Person(CARL, "Carl", ""), "Blocked"), "Blocked")

    def test_member_lists_are_read_once_for_all_worlds(self):
        feed = self.make_feed()
        self.fake.member_lists = {WORLD: (ME, ALEX), WORLD2: SocialError("forbidden", 403)}
        worlds = [(WORLD, "test5"), (WORLD2, "Test3")]
        alex, bea = Person(ALEX, "Alex", "alex"), Person(BEA, "bea", "bea")
        self.assertIsNone(feed.shared_worlds(alex, [WORLD, WORLD2]))      # not loaded: hidden
        landed = []
        feed.read_members(worlds, lambda: landed.append(1))
        self.settle()
        self.assertEqual(landed, [1])
        self.assertEqual([c for c in self.fake.calls if c[0] == "members"], [("members", WORLD), ("members", WORLD2)])
        self.assertEqual(feed.shared_worlds(alex, [WORLD, WORLD2]), (["test5"], False))
        self.assertEqual(feed.shared_worlds(bea, [WORLD, WORLD2]), ([], False))
        self.assertTrue(feed.is_member(WORLD, alex))
        self.assertIsNone(feed.is_member(WORLD2, alex))
        self.assertFalse(feed.read_members(worlds))                       # held for a minute
        self.clock[0] += friends_feed.MEMBERS_FOR + 1
        self.assertTrue(feed.read_members(worlds))
        self.settle()
        many = [(str(uuid.UUID(int=500 + n)), "w") for n in range(friends_feed.MEMBERS_MAX_WORLDS + 1)]
        self.assertFalse(feed.read_members(many))                          # too many worlds: nothing read


class ToastTests(Case):
    def test_request_toast_timing_dedupe_and_at_most_two(self):
        from PySide6.QtWidgets import QWidget
        area = QWidget()
        area.resize(1200, 800)
        area.show()
        self.addCleanup(area.close)
        host = ToastHost(area)
        shown = [host.show(f"Request {n}", "", "info", [("Accept", lambda: None), ("Decline", lambda: None)],
                           8000, in_ms=200, out_ms=140, key=f"r{n}") for n in range(5)]
        self.assertIsNone(host.show("again", key="r4"))      # the same request never twice at once
        self.assertEqual(len(host.toasts), 2)   # at most two (build13 feedback)
        toast = shown[-1]
        self.assertEqual((toast.in_ms, toast.out_ms, toast.timer.interval()), (200, 140, 8000))
        toast.enterEvent(None)
        self.assertFalse(toast.timer.isActive())              # waits under the pointer
        toast.leaveEvent(None)
        self.assertTrue(toast.timer.isActive())

    def test_toast_frames_fade_steadily(self):
        from PySide6.QtWidgets import QWidget, QGraphicsOpacityEffect
        area = QWidget()
        area.resize(1200, 800)
        area.show()
        self.addCleanup(area.close)
        toast = ToastHost(area).show("Carl wants to be your friend", "", "info", None, 8000, in_ms=200, out_ms=140)
        animation = toast.timeline.animation
        animation.pause()
        values = []
        for ms in range(0, 201, 16):
            animation.setCurrentTime(ms)
            effect = toast.graphicsEffect()
            values.append(effect.opacity() if isinstance(effect, QGraphicsOpacityEffect) else 1.0)
        self.assertEqual(values, sorted(values))
        self.assertTrue(all(b - a < 0.3 for a, b in zip(values, values[1:])), values)
        self.assertFalse(animation.big)


class FrameTests(Case):
    """Tab switch and a card changing group, stepped 16 ms at a time: steady, small steps that land exactly.
    Both are small motions, so the frame clock steps them every frame (cadence rules: only big ones wait)."""

    def step(self, tween, read):
        animation = tween.animation
        self.assertIsNotNone(animation, "should animate")
        self.assertFalse(animation.big)
        animation.pause()
        seen = [read()]
        ms = 0
        while ms < animation.duration():
            ms = min(ms + 16, animation.duration())
            animation.setCurrentTime(ms)
            self.app.processEvents()
            seen.append(read())
        return animation.duration(), seen

    def steady(self, seen, total):
        steps = [abs(b - a) for a, b in zip(seen, seen[1:])]
        self.assertTrue(all(s <= max(4, total * 0.2) for s in steps), steps)

    def test_tab_switch_slides_steadily(self):
        screens = ScreenTests("test_page_groups_counts_and_header")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        window = screens.make_window()
        view = screens.open_friends(window)
        self.feed = screens.feed
        start = view.tabs.selected_rect().x()
        view.show_tab("crews")
        end = view.tabs.selected_rect().x()
        duration, seen = self.step(view.tabs.slide, lambda: view.tabs.rect_at(view.tabs.slide.value).x())
        self.assertEqual(duration, 300)
        self.assertAlmostEqual(seen[-1], end, delta=0.5)
        self.steady(seen, abs(end - start))

    def test_a_card_changing_group_moves_once_per_two_seconds(self):
        screens = ScreenTests("test_page_groups_counts_and_header")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        window = screens.make_window()
        window.resize(1360, 900)
        view = screens.open_friends(window)
        board = view.board
        clock = [5000.0]
        board.now = lambda: clock[0]
        bea = board.cards[BEA]
        before = bea.geometry().topLeft()
        people_ = {p.user_id: p for p in people()}
        people_[BEA] = replace(people_[BEA], presence=presence(True, "playing"))
        board.set_people(people_)
        self.assertIn(BEA, board.motions)
        motion = board.motions[BEA][2]
        duration, seen = self.step(motion, lambda: bea.y())
        self.assertEqual(duration, 240)
        target = bea.geometry().topLeft()
        self.assertNotEqual(before, target)
        self.steady(seen, abs(target.y() - before.y()))
        people_[BEA] = replace(people_[BEA], presence=presence(True))
        clock[0] += 1.0
        board.set_people(people_)
        self.assertEqual(board.placed[BEA], "game")           # held: it moved less than 2 s ago
        self.assertTrue(board.held.isActive())
        clock[0] += 1.1
        board.set_people(people_)
        self.assertEqual(board.placed[BEA], "online")


if __name__ == "__main__":
    unittest.main()
