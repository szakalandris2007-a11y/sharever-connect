"""Friends and crews: the contract 2.4 client, the Qt model and the Friends / Invite friends UI."""

import io
import json
import time
import unittest
import urllib.error
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QLineEdit

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton

from sharever_connect.ark_worlds import World
from sharever_connect.components import apply_theme
from sharever_connect.device_session import Connection, ConnectionState
from sharever_connect.social import (
    _CONTRACT, ENDPOINTS, SOCIAL_MINOR, Friends, Members, Person, SocialClient, SocialError, handle_text, message,
)
from sharever_connect.social_qt import SocialModel

ME = str(uuid.UUID(int=1))
ALEX = str(uuid.UUID(int=2))
BEA = str(uuid.UUID(int=3))
CARL = str(uuid.UUID(int=4))
REQUEST = str(uuid.UUID(int=10))
WORLD_KEY = "d" * 32
WORLD = str(uuid.UUID(hex=WORLD_KEY))
RUN = "8a1c2b3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
CREW = str(uuid.UUID(int=20))
STAMP = "2026-12-07T10:00:00Z"


def person(user_id, name, handle, **extra):
    return {"userId": user_id, "displayName": name, "handle": handle, **extra}


FRIENDS = {
    "friends": [person(ALEX, "Alex", "alex"), person(BEA, "Bea", "bea")],
    "incoming": [{**person(CARL, "Carl", "carl"), "requestId": REQUEST, "createdAt": STAMP}],
    "outgoing": [],
}
CREWS = {"crews": [{"crewId": CREW, "name": "Night Raiders", "role": "owner",
                    "members": [{**person(ME, "Me", "me"), "role": "owner"},
                                {**person(ALEX, "Alex", "alex"), "role": "member"}],
                    "worlds": [{"worldId": WORLD, "name": "Crew Ragnarok"}]}]}
MEMBERS = {"privacy": "friends", "crewId": None, "crewName": None,
           "members": [{**person(ME, "Me", "me"), "role": "owner", "canHost": True},
                       {**person(ALEX, "Alex", "alex"), "role": "player", "canHost": False}]}


def window_module():
    from sharever_connect import window
    return window


class Reply:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def read(self, limit=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Opener:
    """urllib.request.urlopen stand-in: records requests, answers from ``replies`` by path."""

    def __init__(self, replies):
        self.replies, self.requests = replies, []

    def __call__(self, request, timeout=None):
        path = request.full_url.split("/connect/v1/", 1)[1]
        self.requests.append((path, json.loads(request.data), request.get_header("Authorization")))
        answer = self.replies[path]
        if isinstance(answer, tuple):
            status, doc = answer
            raise urllib.error.HTTPError(request.full_url, status, "error", {},
                                         io.BytesIO(json.dumps(doc).encode()))
        if isinstance(answer, Exception):
            raise answer
        return Reply(200, answer if isinstance(answer, bytes) else json.dumps(answer).encode())


def client(replies, token="device-token"):
    opener = Opener(replies)
    return SocialClient("https://sharever.app", lambda: token, opener), opener


class ModsPostTests(unittest.TestCase):
    """SocialClient.mods_post, the real path every Mods call takes (22 Dec review)."""

    def test_a_429_keeps_the_sites_own_word(self):
        from sharever_connect.mods_api import ModsError
        social, _ = client({"mods/doctor": (429, {"error": "daily_limit", "limit": 5, "retryAfterSec": 3600})})
        with self.assertRaises(ModsError) as caught:
            social.mods_post("mods/doctor", {})
        self.assertEqual(caught.exception.code, "daily_limit")
        self.assertEqual(caught.exception.retry_after, 3600)
        social, _ = client({"mods/doctor": (429, {})})
        with self.assertRaises(ModsError) as caught:
            social.mods_post("mods/doctor", {})
        self.assertEqual(caught.exception.code, "rate_limited")

    def test_the_ai_routes_wait_longer_than_social_calls(self):
        seen = {}
        class Slow(Opener):
            def __call__(self, request, timeout=None):
                seen[request.full_url.split("/connect/v1/", 1)[1]] = timeout
                return super().__call__(request, timeout)
        opener = Slow({"mods/doctor": {"ok": True}, "mods/build": {"ok": True}, "roadmap/list": {"ok": True}})
        social = SocialClient("https://sharever.app", lambda: "device-token", opener)
        for path in ("mods/doctor", "mods/build", "roadmap/list"):
            social.route(path, {})
        self.assertGreaterEqual(seen["mods/doctor"], 60)
        self.assertGreaterEqual(seen["mods/build"], 60)
        self.assertEqual(seen["roadmap/list"], 15)

    def test_every_mods_error_reaches_the_page_as_a_mods_error(self):
        from sharever_connect.mods_api import ModsError
        for status, doc, code in ((409, {"error": "conflict", "reason": "owner_blocked"}, "conflict"),
                                  (403, {"error": "forbidden", "reason": "hidden"}, "forbidden"),
                                  (413, {}, "payload_too_large"), (500, {}, "server_error"), (404, {}, "not_found")):
            social, _ = client({"modlists/save": (status, doc)})
            with self.subTest(status=status), self.assertRaises(ModsError) as caught:
                social.mods_post("modlists/save", {})
            if status in (409, 403, 500, 404):
                self.assertEqual(caught.exception.code, code)

    def test_a_reply_cut_off_half_way_is_a_network_problem_not_a_crash(self):
        import http.client
        from sharever_connect.mods_api import ModsError
        social, _ = client({"mods/doctor": http.client.IncompleteRead(b"{")})
        with self.assertRaises(ModsError) as caught:
            social.mods_post("mods/doctor", {})
        self.assertEqual(caught.exception.code, "network")

    def test_other_alphabets_are_counted_as_the_bytes_they_are(self):
        social, opener = client({"mods/doctor": {"ok": True}})
        social.route("mods/doctor", {"note": "Привет" * 5000})   # 60 KB of UTF-8; escaped it was 180 KB
        self.assertEqual(opener.requests[-1][1]["note"][:6], "Привет")


class ContractTests(unittest.TestCase):
    def test_every_social_path_is_in_the_pinned_contract_with_strict_requests(self):
        self.assertEqual(SOCIAL_MINOR, 4)
        self.assertEqual(_CONTRACT["social"]["contractMinor"], 4)
        for path, response in ENDPOINTS.items():
            with self.subTest(path=path):
                request, answer = _CONTRACT["endpoints"][path][:2]
                self.assertEqual(answer, response)
                self.assertFalse(_CONTRACT["schemas"][request].get("additionalProperties", True))


class ClientTests(unittest.TestCase):
    def test_friends_are_read_lowercased_and_plain(self):
        doc = json.loads(json.dumps(FRIENDS))
        doc["friends"][0]["userId"] = ALEX.upper()
        doc["friends"][0]["displayName"] = "Al‮ex\n<b>"
        social, opener = client({"social/friends": doc})
        friends = social.friends()
        self.assertEqual(opener.requests, [("social/friends", {}, "Device device-token")])
        self.assertEqual(friends.friends[0].user_id, ALEX)
        self.assertEqual(friends.friends[0].name, "Alex <b>")   # no direction marks or line breaks
        self.assertEqual(friends.incoming[0].request_id, REQUEST)
        self.assertEqual(friends.incoming[0].tag, "@carl")

    def test_requests_are_checked_before_anything_is_sent(self):
        social, opener = client({"social/friend-request": {"ok": True, "requestId": REQUEST}})
        self.assertEqual(social.request_friend("  @Alex "), REQUEST)
        self.assertEqual(opener.requests[-1][1], {"handle": "Alex"})
        for bad in ("", "@", "two words", "x" * 41, None):
            with self.subTest(handle=bad), self.assertRaises(SocialError) as caught:
                social.request_friend(bad)
            self.assertEqual(caught.exception.code, "invalid_request")
        for call in (lambda: social.respond("nope", True), lambda: social.invite("w", ALEX),
                     lambda: social.members("1"), lambda: social.join_crew("short")):
            with self.assertRaises(SocialError):
                call()
        self.assertEqual(len(opener.requests), 1)

    def test_crews_join_members_and_invite(self):
        social, opener = client({"social/crews": CREWS, "worlds/members": MEMBERS,
                                 "social/crew-join": {"ok": True, "crewId": CREW, "name": "Night Raiders"},
                                 "worlds/invite": {"ok": True}, "social/friend-respond": {"ok": True}})
        crew, = social.crews()
        self.assertEqual((crew.name, crew.role, crew.worlds), ("Night Raiders", "owner", ((WORLD, "Crew Ragnarok"),)))
        self.assertEqual(social.join_crew("AB" * 16), (CREW, "Night Raiders"))
        self.assertEqual(opener.requests[-1][1], {"inviteCode": "ab" * 16})
        members = social.members(WORLD)
        self.assertEqual(members.privacy, "friends")
        self.assertEqual([(p.label, p.can_host) for p in members.members], [("Me", True), ("Alex", False)])
        social.invite(WORLD, BEA)
        self.assertEqual(opener.requests[-1], ("worlds/invite", {"worldId": WORLD, "userId": BEA}, "Device device-token"))
        social.respond(REQUEST, False)
        self.assertEqual(opener.requests[-1][1], {"requestId": REQUEST, "accept": False})

    def test_world_requests_and_appear_offline_2_6(self):
        social, opener = client({"worlds/request": {"ok": True, "playRunId": RUN.upper()},
                                 "presence/set": {"appearOffline": True}})
        self.assertEqual(social.request_world(WORLD, "start", "k" * 32), RUN)
        self.assertEqual(opener.requests[-1], ("worlds/request", {"worldId": WORLD, "action": "start",
                                                                  "idempotencyKey": "k" * 32}, "Device device-token"))
        for world, action, key in ((WORLD, "restart", "k" * 32), ("nope", "stop", "k" * 32), (WORLD, "stop", "short")):
            with self.subTest(action=action, key=key), self.assertRaises(SocialError) as caught:
                social.request_world(world, action, key)
            self.assertEqual(caught.exception.code, "invalid_request")
        self.assertEqual(len(opener.requests), 1)            # nothing odd is sent
        self.assertIs(social.set_appear_offline(1), True)
        self.assertEqual(opener.requests[-1][1], {"appearOffline": True})
        busy, _ = client({"worlds/request": (409, {"error": "fenced"})})
        with self.assertRaises(SocialError) as caught:
            busy.request_world(WORLD, "stop", "k" * 32)
        self.assertEqual(caught.exception.code, "fenced")
        odd, _ = client({"worlds/request": {"ok": False}})
        with self.assertRaises(SocialError) as caught:
            odd.request_world(WORLD, "save", "k" * 32)
        self.assertEqual(caught.exception.code, "bad_answer")

    def test_claim_host_names_the_latest_save_it_needs_2_7(self):
        latest = {"sha256": "ab" * 32, "sizeBytes": 1234, "hostEpoch": 5, "savedAt": "2026-12-08T00:10:00Z"}
        social, opener = client({"worlds/claimHost": (409, {"error": "needs_latest_save", "latest": latest})})
        with self.assertRaises(SocialError) as caught:
            social.claim_host(WORLD, "k" * 32)
        self.assertEqual((caught.exception.code, caught.exception.latest), ("needs_latest_save", latest))
        odd, _ = client({"worlds/claimHost": (409, {"error": "needs_latest_save", "latest": {"sha256": "x"}})})
        with self.assertRaises(SocialError) as caught:
            odd.claim_host(WORLD, "k" * 32)
        self.assertIsNone(caught.exception.latest)                  # unreadable: no pull, only the choice
        ok, opener = client({"worlds/claimHost": {"ok": True, "hostEpoch": 6}})
        self.assertEqual(ok.claim_host(WORLD, "k" * 32, True), 6)
        self.assertEqual(opener.requests[-1][1], {"worldId": WORLD, "idempotencyKey": "k" * 32,
                                                  "continueFromLastSave": True})

    def test_errors_map_to_codes_whatever_the_reason_text(self):
        cases = {(401, "revoked"): "unauthorized", (401, "unknown_device"): "unauthorized",
                 (429, "slow down"): "rate_limited", (409, "already_friends"): "already_friends",
                 (404, "not_found"): "not_found", (403, "forbidden"): "forbidden", (500, None): "server_error",
                 (410, None): "expired", (410, "expired"): "expired"}
        for (status, reason), code in cases.items():
            with self.subTest(status=status, reason=reason):
                social, _ = client({"social/friends": (status, {"error": reason} if reason else {})})
                with self.assertRaises(SocialError) as caught:
                    social.friends()
                self.assertEqual((caught.exception.code, caught.exception.status), (code, status))

    def test_odd_answers_network_and_missing_token(self):
        for answer, code in ((b"not json", "bad_answer"), ({"friends": []}, "bad_answer"),
                             (b"x" * (600 * 1024), "bad_answer"), (urllib.error.URLError("down"), "network")):
            with self.subTest(code=code):
                social, _ = client({"social/friends": answer})
                with self.assertRaises(SocialError) as caught:
                    social.friends()
                self.assertEqual(caught.exception.code, code)
        social, opener = client({"social/friends": FRIENDS}, token=None)
        with self.assertRaises(SocialError) as caught:
            social.friends()
        self.assertEqual(caught.exception.code, "unauthorized")
        self.assertEqual(opener.requests, [])

    def test_messages_say_what_to_do(self):
        self.assertIn("Choose your own name first", message(SocialError("forbidden")))
        self.assertIn("owner", message(SocialError("forbidden"), "invite", {"forbidden": "Only the owner"}))
        self.assertIn("(error 502)", message(SocialError("server_error", 502), "load your friends"))
        self.assertEqual(handle_text("@bea"), "bea")


class FakeClient:
    """A SocialClient with canned answers; calls are recorded (they run on the model's worker thread)."""

    def __init__(self):
        self.calls = []
        self.fail = {}
        self.answers = {}   # 2.8 path -> reply (or SocialError, or a list of them in turn)
        self.crew_list = ()
        self.members_doc = Members("friends", "", "", (Person(ME, "Me", "me", "owner", True),
                                                       Person(ALEX, "Alex", "alex", "player")))
        self.state = Friends((Person(ALEX, "Alex", "alex"), Person(BEA, "Bea", "bea")),
                             (Person(CARL, "Carl", "carl", request_id=REQUEST),), ())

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
        return REQUEST

    def respond(self, request_id, accept):
        self._call("respond", request_id, accept)

    def join_crew(self, code):
        self._call("join_crew", code)
        return CREW, "Night Raiders"

    def members(self, world_id):
        self._call("members", world_id)
        return self.members_doc

    def invite(self, world_id, user_id):
        self._call("invite", world_id, user_id)

    def request_world(self, world_id, action, key):
        self._call("request_world", world_id, action, key)
        return RUN

    def set_appear_offline(self, value):
        self._call("set_appear_offline", value)
        return value

    def parity(self, path, body=None):
        self._call("parity", path, body)
        answer = self.answers[path]
        if isinstance(answer, list):    # answers in turn
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def session(minor=4, state=ConnectionState.CONNECTED):
    return SimpleNamespace(connection=Connection(state, "Linked."), site_minor=minor)


class QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def tearDown(self):
        # Widgets a test dropped are collected here, between tests, not by a garbage collection that
        # happens to run inside Qt's event loop while one of them is getting an event: about one full run
        # in four ended in an access violation that way (0.4.9).
        import gc
        gc.collect()
        super().tearDown()

    def settle(self, model, timeout=5):
        deadline = time.monotonic() + timeout
        while (model.busy or model.loading) and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertFalse(model.busy, "social call did not finish")


class ModelTests(QtCase):
    def make(self, minor=4, state=ConnectionState.CONNECTED, **kwargs):
        self.fake = FakeClient()
        self.clock = [100.0]
        model = SocialModel(self.fake, session(minor, state), now=lambda: self.clock[0], **kwargs)
        self.addCleanup(model.close)
        return model

    def test_gated_on_the_link_and_the_sites_contract(self):
        model = self.make(minor=3)
        self.assertIn("being updated", model.gate())
        self.assertFalse(model.refresh())
        model.session.site_minor = 4
        self.assertEqual(model.gate(), "")
        model.session.connection = Connection(ConnectionState.LOST, "")
        self.assertIn("can’t reach Sharever", model.gate(), "the link is down: this PC is still signed in")
        model.session.connection = Connection(ConnectionState.RECONNECT, "")
        self.assertIn("Sign in", model.gate())
        self.assertFalse(model.refresh())
        self.assertEqual(self.fake.calls, [])
        self.assertIn("not in this build", SocialModel(None, session()).gate().replace("aren’t", "not"))

    def test_removing_connect_also_removes_this_pc_from_the_account(self):
        from sharever_connect.uninstall import DEVICE_FORGOTTEN
        model = self.make(minor=8)
        self.fake.answers["devices/list"] = {"devices": [
            {"deviceId": "11111111-1111-4111-8111-111111111111", "name": "PC", "isThisDevice": False},
            {"deviceId": "22222222-2222-4222-8222-222222222222", "name": "PC", "isThisDevice": True}]}
        self.fake.answers["devices/revoke"] = {"ok": True}
        self.assertEqual(model.forget_this_device(), DEVICE_FORGOTTEN)
        self.assertEqual(self.fake.calls[-1], ("parity", "devices/revoke",
                                               {"deviceId": "22222222-2222-4222-8222-222222222222"}))
        self.fake.answers["devices/revoke"] = SocialError("forbidden")
        self.assertIsNone(model.forget_this_device())     # the removal goes on; the website can do it
        self.fake.answers["devices/list"] = {"devices": []}
        self.assertIsNone(model.forget_this_device())     # never guesses which PC is this one

    def test_refresh_is_throttled_and_loads_friends(self):
        model = self.make()
        self.assertTrue(model.refresh())
        self.settle(model)
        self.assertTrue(model.loaded)
        self.assertEqual(model.friend_ids(), {ALEX, BEA})
        self.assertFalse(model.refresh())            # within REFRESH_EVERY
        self.clock[0] += 21
        self.assertTrue(model.refresh())
        self.settle(model)
        self.assertEqual(self.fake.calls.count(("friends",)), 2)

    def test_an_unlinked_device_asks_the_session_to_check(self):
        unauthorized = MagicMock()
        model = self.make(unauthorized=unauthorized)
        self.fake.fail["friends"] = SocialError("unauthorized", 401)
        model.refresh()
        self.settle(model)
        unauthorized.assert_called_once_with()
        self.assertIn("signed out of Sharever", model.error)

    def test_actions_report_back_and_refresh(self):
        model = self.make()
        results = []
        model.add_friend("bea", lambda result, error: results.append((result, error)))
        self.settle(model)
        self.assertEqual(results, [(REQUEST, None)])
        self.assertIn(("friends",), self.fake.calls)   # the list is read again right after
        self.fake.fail["join_crew"] = SocialError("not_found", 404)
        model.join_crew("ab" * 16, lambda result, error: results.append((result, error)))
        self.settle(model)
        self.assertIn("doesn’t match a crew", results[-1][1])

    def test_invites_count_already_members_as_done_and_stop_on_a_real_error(self):
        model = self.make()
        results = []
        model.invite(WORLD, [ALEX, BEA], lambda count, error: results.append((count, error)))
        self.settle(model)
        self.assertEqual(results, [(2, None)])
        calls = []

        def invite(world_id, user_id):
            calls.append(user_id)
            raise {ALEX: SocialError("conflict", 409), BEA: SocialError("forbidden", 403)}[user_id]

        self.fake.invite = invite
        model.invite(WORLD, [ALEX, BEA, CARL], lambda count, error: results.append((count, error)))
        self.settle(model)
        self.assertEqual(calls, [ALEX, BEA])
        self.assertEqual(results[-1][0], 1)
        self.assertIn("Only the world’s owner", results[-1][1])

    def test_start_requests_and_appear_offline_wait_for_a_2_6_site(self):
        model = self.make(minor=5)
        self.assertFalse(model.requests)
        model.session.site_minor = 6
        self.assertTrue(model.requests)
        answers = []
        self.assertTrue(model.request_world(WORLD, "start", lambda result, error: answers.append((result, error))))
        self.settle(model)
        name, world, action, key = self.fake.calls[-1]
        self.assertEqual((name, world, action, len(key)), ("request_world", WORLD, "start", 32))
        self.assertEqual(answers, [(RUN, None)])
        self.fake.fail["request_world"] = SocialError("fenced", 409)
        model.request_world(WORLD, "stop", lambda result, error: answers.append((result, error)))
        self.settle(model)
        self.assertIn("didn’t finish", answers[-1][1])
        model.set_appear_offline(True, lambda result, error: answers.append((result, error)))
        self.settle(model)
        self.assertEqual(answers[-1], (True, None))
        model.session.requests_refused = True
        self.assertFalse(model.requests)

    def test_this_pc_asks_for_its_work_as_soon_as_a_start_is_taken(self):
        """It waited for the next heartbeat: 55 seconds between Start and ARK on 23 Dec."""
        model = self.make()
        asked = []
        model.session.report_now = lambda: asked.append(1) or True
        model.request_world(WORLD, "start", lambda *_: None)
        self.settle(model)
        model.request_world_code(WORLD, "start", lambda *_: None)
        self.settle(model)
        self.assertEqual(len(asked), 2)
        self.fake.fail["request_world"] = SocialError("fenced", 409)
        model.request_world_code(WORLD, "start", lambda *_: None)
        self.settle(model)
        self.assertEqual(len(asked), 2, "a refused start brings no work")

    def test_closed_model_drops_results(self):
        model = self.make()
        model.refresh()
        model.close()
        self.settle(model)
        self.assertFalse(model.available)


class ScreenTests(QtCase):
    def make(self, minor=4):
        from tests.test_ui import IDLE, ScreenTests as Screens

        self.fake = FakeClient()
        self.model = SocialModel(self.fake, session(minor))
        self.addCleanup(self.model.close)
        self.screens = Screens("run")
        self.screens.app = self.app
        self.addCleanup(self.screens.doCleanups)
        self.window = self.screens.make(IDLE, social=self.model)
        self.toasts = []
        self.window.ctx.toast = lambda *args, **kwargs: self.toasts.append(args)
        return self.window

    def buttons(self, widget, text):
        # A world card's "…" button has no words, only its name ("More for …", Mossort step 4). build13: a card
        # shows neither; they stay as the source of its page's main button and menu ("cardHidden").
        return [item for item in widget.findChildren(QPushButton) if (
            item.isVisibleTo(widget) or item.property("cardHidden")) and (
            item.text() == text or (text == "More" and not item.text()
                                    and item.accessibleName().startswith("More for ")))]

    def web_starts(self, widget):
        """Start buttons of sharever.app rows (a world kept on this PC has its own Start too)."""
        return [item for item in widget.findChildren(QPushButton)
                if (item.isVisibleTo(widget) or item.property("cardHidden")) and item.property("web")
                and item.text() == "Start"]

    def drain(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def test_friends_has_a_page_and_games_comes_later(self):
        from sharever_connect.views import common

        window = self.make()
        for gone in ("NEWS",):
            self.assertFalse(hasattr(common, gone), gone)
        shown = [control for control in window.nav.values() if not control.isHidden()]
        self.assertEqual([control.text() for control in sorted(shown, key=lambda c: c.y())],
                         ["Home", "Worlds", "Mods", "Friends", "Help", "Support", "Settings"])   # 0.5.0: Mods after Worlds
        # Games has its page since build13 (ARK on one big card): nothing is greyed for later now.
        self.assertEqual(window.later, [])
        window.update_more_menu()
        self.assertEqual([action.text() for action in window.more_menu.actions() if action.text() and action.isVisible()],
                         ["Check for updates", "What's new", "Report a problem", "Diagnostics", "Full screen",
                          "About", "Quit Sharever"])   # build13 feedback: one Diagnostics item

    def test_a_web_world_starts_from_connect_on_a_2_6_site(self):
        window = self.make(minor=6)
        web = World(WORLD_KEY, "Ragnarok", "Crew Ragnarok", "x", studio=True, managed_epoch=2)
        self.screens.hosting.web_worlds = (web,)
        self.screens.hosting.deleted_worlds = MagicMock(return_value=[])
        view = self.screens.worlds_with(window)
        self.assertEqual(self.buttons(view, "Start on website"), [])
        start, = self.web_starts(view)
        start.click()
        self.assertEqual(self.buttons(view, "Starting…")[0].isEnabled(), False)
        self.settle(self.model)
        self.drain()
        self.assertEqual(self.fake.calls[-1][:3], ("request_world", WORLD, "start"))
        self.assertEqual(self.toasts[-1][0], "Starting Crew Ragnarok")
        self.assertEqual(len(self.web_starts(view)), 1)
        self.model.session.site_minor = 5
        view.refresh()
        self.drain()
        # Worlds start only in Connect: an older site gets a Start that waits, never a trip to the website.
        self.assertEqual(self.buttons(view, "Start on website"), [])
        self.assertEqual(len(self.web_starts(view)), 0)

    def test_crew_worlds_start_here_after_a_yes(self):
        from sharever_connect.components import Dialog
        from sharever_connect.crew_hosting import CrewCopy

        window = self.make(minor=7)
        copy = CrewCopy(WORLD, "Crew Ragnarok", "Ragnarok", None, 3, 4)
        asked = []

        class Crew:
            available, starting = True, None

            def copies(self):
                return [copy]

            def start_here(self, world_id, done, continue_from_last=False):
                asked.append((world_id, continue_from_last))
                done(*answers.pop(0))
                return True

        answers = [(None, "Your copy isn’t the world’s newest save yet.", "needs_latest_save"), (5, None, None)]
        window.ctx.crew = Crew()
        self.screens.hosting.web_worlds = ()
        self.screens.hosting.deleted_worlds = MagicMock(return_value=[])
        view = self.screens.worlds_with(window)
        self.assertTrue(view.crew_card.isVisibleTo(view))
        start, = self.buttons(view.crew_card, "Start")
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Rejected):
            start.click()
        self.assertEqual(asked, [])                         # nothing without a yes
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Accepted):
            start.click()                                   # yes, then yes to "continue from my copy"
        self.assertEqual(asked, [(WORLD, False), (WORLD, True)])
        self.assertEqual(self.toasts[-1][0], "Starting Crew Ragnarok here")
        window.ctx.crew.available = False
        view.refresh_crew()
        self.assertFalse(view.crew_card.isVisibleTo(view))

    def parity_window(self):
        window = self.make(minor=8)
        self.model.session.crew_replicas = True
        self.model.session.app_parity = True
        self.screens.hosting.web_worlds = ()
        self.screens.hosting.deleted_worlds = MagicMock(return_value=[])
        return window

    def parity_calls(self):
        return [call[1:] for call in self.fake.calls if call[0] == "parity"]

    def test_web_worlds_join_the_one_list_and_are_managed_on_the_site(self):
        from sharever_connect.views import common as common_views, web_worlds

        window = self.parity_window()
        summary = {"worldId": WORLD, "name": "Crew Ragnarok", "mapId": "Ragnarok", "status": "running",
                   "role": "owner", "hostName": "Anna", "hostIsThisDevice": False, "revision": 3, "modsCount": 1}
        self.fake.answers = {"worlds/list": {"worlds": [summary]}}
        view = self.screens.worlds_with(window)
        view.web.load()
        self.settle(self.model)
        self.drain()
        self.assertEqual(web_worlds.status_text(summary), "Running on Anna’s PC")
        self.assertEqual(web_worlds.status_text({**summary, "status": "host_offline"}), "Host PC offline")
        self.assertTrue(view.list_card.isVisibleTo(view))
        texts = [item.text() for item in view.findChildren(QLabel) if item.isVisibleTo(view)]
        self.assertIn("Crew Ragnarok", texts)
        self.assertIn("Ragnarok · on Anna’s PC", texts)   # the pill beside it says Running
        more = [b for b in self.buttons(view, "More") if b.accessibleName() == "More for Crew Ragnarok"][0]
        # Running on Anna's PC: Join is the row's action, and only that PC can stop it.
        self.assertEqual([action.text() for action in more.popup_menu.actions()],
                         ["Change picture…"])   # no links out to sharever.app (build12, the owner)
        self.assertEqual(len(self.buttons(view, "Join")), 1)
        self.assertEqual(self.buttons(view, "Stop"), [])
        for word in ("Settings…", "New web world", "Delete", "Members…"):
            self.assertEqual(self.buttons(view, word), [])
        # Worlds step 2: one New world, in the header, made in Connect; nothing per row.
        self.assertEqual([b.accessibleName() for b in self.buttons(view, "New world")], ["New world"])
        # The card opens the world's page (Mossort step 4): Overview. No links out to the world's page on
        # sharever.app any more (build12, the owner): its parts come into Connect.
        key = next(k for k in view.rows_by_key() if k[0] == "web")
        view.select(key)
        self.app.processEvents()
        page = window.views[common_views.HOSTING]
        self.assertEqual([b for b in page.findChildren(QPushButton) if "sharever.app" in b.accessibleName()], [])
        self.assertIn("Running", [item.text() for item in page.findChildren(QLabel)])
        self.model.session.app_parity = False
        view.refresh()
        self.drain()
        self.assertNotIn("Crew Ragnarok", [item.text() for item in view.findChildren(QLabel) if item.isVisibleTo(view)])

    def test_settings_link_to_the_account_and_pcs_on_the_site(self):
        from sharever_connect.components import AccordionRow
        from sharever_connect.views.common import SETTINGS

        window = self.parity_window()
        window.nav[SETTINGS].click()
        self.drain()
        page = window.views[SETTINGS]
        self.assertFalse(hasattr(page, "account_card"))
        # Round 2: one column of folding groups; Account and PCs holds the link to the site.
        self.assertEqual(page.findChildren(AccordionRow), [])
        self.assertIn("Account and PCs", page.groups)
        page.groups["Account and PCs"].set_expanded(True, animate=False)
        page.groups["About Connect"].set_expanded(True, animate=False)
        # 21 Dec web cleanup: no "Account on sharever.app" row; the account is in Connect.
        self.assertEqual([b for b in page.findChildren(QPushButton) if b.accessibleName() == "Account on Sharever"], [])
        self.assertEqual(self.buttons(page, "Your PCs on sharever.app"), [])   # PCs come into Connect (build12)
        page.open_section("remove")   # its own card since 20 Dec (the owner)
        self.assertEqual(len(self.buttons(page, "Remove…")), 1)
        self.assertIsNone(page.section, "on the first page, not behind More settings (the owner, 25 Dec)")
        self.assertTrue(self.buttons(page, "Remove…")[0].isVisibleTo(page))
        self.assertNotIn("account/profile", [path for path, _ in self.parity_calls()])

    def test_appear_offline_switch_by_the_name(self):
        window = self.make(minor=5)
        window.update_account()
        self.assertFalse(window.presence_usable())          # an older sharever.app: no Online / Offline menu
        self.assertFalse(window.account_chevron.isVisibleTo(window))
        self.model.session.site_minor = 6
        self.model.session.appear_offline = True
        window.update_account()
        self.assertTrue(window.presence_usable())
        self.assertTrue(window.offline_action.isChecked())
        self.assertEqual(window.account_detail.text(), "Appear offline")   # Mossort's footer words
        self.assertEqual(window.account_dot.tone, "neutral")   # no green dot while offline
        self.assertIn("can’t join", window.presence_text.text())
        window.online_action.trigger()                        # back to online
        self.assertFalse(window.online_action.isEnabled())    # one change at a time
        self.settle(self.model)
        self.assertEqual(self.fake.calls.count(("set_appear_offline", False)), 1)   # friends may be read beside it
        self.assertIs(self.model.session.appear_offline, False)
        self.assertTrue(window.online_action.isChecked())
        self.assertTrue(window.online_action.isEnabled())
        self.assertNotEqual(window.account_detail.text(), "Appear offline")
        self.assertEqual(window.presence_text.text(), window_module().ONLINE_TEXT)
        # build13 feedback: a change shows no popup (the dot and the tick say it), and Sign out is at the bottom.
        self.assertFalse([toast for toast in window.toasts.toasts if not toast.closing])
        # 0.5.0: Invisible sits between them only once the site sends presenceMode (test_mods_community).
        texts = [action.text() for action in window.account_menu.actions() if action.text() and action.isVisible()]
        self.assertEqual(texts[:2], ["Online", "Appear offline"])
        self.assertEqual(texts[-1], "Sign out")

    def test_a_kept_web_world_has_no_invite_and_links_to_the_site(self):
        from sharever_connect.views.common import WORLDS

        window = self.make()
        self.model.refresh()
        self.settle(self.model)
        web = World(WORLD_KEY, "Ragnarok", "Crew Ragnarok", "x", studio=True, managed_epoch=2)
        self.screens.hosting.web_worlds = (web,)
        self.screens.hosting.deleted_worlds = MagicMock(return_value=[])
        view = self.screens.worlds_with(window)
        menus = [item.popup_menu for item in self.buttons(view, "More")]
        names = [action.text() for menu in menus for action in menu.actions()]
        self.assertNotIn("Invite friends…", names)
        self.assertNotIn("World settings…", names)
        self.assertNotIn("Manage on Sharever", names)   # no links out to sharever.app (build12, the owner)
        self.assertIn("Server password and players…", names)

if __name__ == "__main__":
    unittest.main()
