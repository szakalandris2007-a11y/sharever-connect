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
                 (404, "not_found"): "not_found", (403, "forbidden"): "forbidden", (500, None): "server_error"}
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
        self.assertIn("Set a handle on sharever.app", message(SocialError("forbidden")))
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
        self.assertIn("newer sharever.app", model.gate())
        self.assertFalse(model.refresh())
        model.session.site_minor = 4
        self.assertEqual(model.gate(), "")
        model.session.connection = Connection(ConnectionState.LOST, "")
        self.assertIn("Link this PC", model.gate())
        self.assertFalse(model.refresh())
        self.assertEqual(self.fake.calls, [])
        self.assertIn("not available", SocialModel(None, session()).gate().replace("aren’t", "not"))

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
        self.assertIn("unlinked", model.error)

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
        self.assertIn("Another PC hosts this world", answers[-1][1])
        model.set_appear_offline(True, lambda result, error: answers.append((result, error)))
        self.settle(model)
        self.assertEqual(answers[-1], (True, None))
        model.session.requests_refused = True
        self.assertFalse(model.requests)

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
        return [item for item in widget.findChildren(QPushButton) if item.text() == text and item.isVisibleTo(widget)]

    def drain(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def friends_page(self):
        from sharever_connect.views.common import FRIENDS

        self.window.nav[FRIENDS].click()
        self.settle(self.model)
        self.drain()
        return self.window.views[FRIENDS]

    def test_an_older_site_shows_update_sharever_instead_of_the_lists(self):
        self.make(minor=3)
        page = self.friends_page()
        self.assertTrue(page.gate.isVisibleTo(page))
        self.assertFalse(page.content.isVisibleTo(page))
        self.assertEqual(page.gate_title.text(), "Update sharever.app")
        self.assertEqual(self.fake.calls, [])

    def test_friends_requests_and_answering(self):
        self.make()
        page = self.friends_page()
        texts = [item.text() for item in page.findChildren(QLabel) if item.isVisibleTo(page)]
        self.assertIn("Alex", texts)
        self.assertIn("Friends · 2", texts)
        self.assertIn("@carl · Wants to be friends", texts)
        self.buttons(page, "Accept")[0].click()
        self.settle(self.model)
        self.assertIn(("respond", REQUEST, True), self.fake.calls)
        self.assertEqual(self.toasts[-1][0], "You and Carl are friends")

    def test_add_friend_by_handle(self):
        self.make()
        page = self.friends_page()
        self.assertFalse(page.send.isEnabled())
        page.handle.setText("not a handle!")
        self.assertFalse(page.send.isEnabled())
        page.handle.setText("@bea")
        self.assertTrue(page.send.isEnabled())
        page.send.click()
        self.settle(self.model)
        self.assertIn(("request_friend", "bea"), self.fake.calls)
        self.assertEqual(page.handle.text(), "")
        self.assertIn("Request sent to @bea", page.add_note.text())

    def test_joining_a_crew_checks_the_code_first(self):
        self.make()
        page = self.friends_page()
        page.code.setText("1234")
        page.join.click()
        self.assertIn("32 letters", page.join_note.text())
        self.assertFalse(any(call[0] == "join_crew" for call in self.fake.calls))
        page.code.setText("AB" * 16)
        page.join.click()
        self.settle(self.model)
        self.assertIn(("join_crew", "AB" * 16), self.fake.calls)
        self.assertEqual(self.toasts[-1][0], "You joined Night Raiders")

    def test_a_web_world_starts_from_connect_on_a_2_6_site(self):
        window = self.make(minor=6)
        web = World(WORLD_KEY, "Ragnarok", "Crew Ragnarok", "x", studio=True, managed_epoch=2)
        self.screens.hosting.web_worlds = (web,)
        self.screens.hosting.deleted_worlds = MagicMock(return_value=[])
        view = self.screens.worlds_with(window)
        self.assertEqual(self.buttons(view, "Start on website"), [])
        start, = self.buttons(view, "Start")
        start.click()
        self.assertEqual(self.buttons(view, "Starting…")[0].isEnabled(), False)
        self.settle(self.model)
        self.drain()
        self.assertEqual(self.fake.calls[-1][:3], ("request_world", WORLD, "start"))
        self.assertEqual(self.toasts[-1][0], "Starting Crew Ragnarok")
        self.assertEqual(len(self.buttons(view, "Start")), 1)
        self.model.session.site_minor = 5
        view.refresh()
        self.drain()
        self.assertEqual(len(self.buttons(view, "Start on website")), 1)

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
        start, = self.buttons(view, "Start here")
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

    def test_web_worlds_show_the_sites_status_and_save_settings_by_revision(self):
        from sharever_connect.components import Dialog
        from sharever_connect.views import web_worlds

        window = self.parity_window()
        summary = {"worldId": WORLD, "name": "Crew Ragnarok", "mapId": "Ragnarok", "status": "running",
                   "role": "owner", "hostName": "Anna", "hostIsThisDevice": False, "revision": 3, "modsCount": 1}
        editable = {"worldId": WORLD, "name": "Crew Ragnarok", "mapId": "Ragnarok", "revision": 3, "canEdit": True,
                    "settings": {"MaxPlayers": 10, "serverPVE": True},
                    "mods": [{"id": "731604991", "label": "Structures Plus", "enabled": True}]}
        self.fake.answers = {"worlds/list": {"worlds": [summary]}, "worlds/get": editable,
                             "worlds/update": [SocialError("stale_revision", 409), {"revision": 5}],
                             "worlds/delete": {"ok": True}}
        view = self.screens.worlds_with(window)
        card = view.web_card
        card.load()
        self.settle(self.model)
        self.drain()
        self.assertTrue(card.isVisibleTo(view))
        self.assertEqual(web_worlds.status_text(summary), "Running on Anna’s PC")
        self.assertEqual(web_worlds.status_text({**summary, "status": "host_offline"}), "Host PC offline")

        def edit(dialog):
            dialog.players.setValue(12)
            dialog.mods[0][1].setChecked(False)
            return Dialog.DialogCode.Accepted

        with patch.object(web_worlds.WorldSettingsDialog, "exec", edit):
            settings, = self.buttons(view, "Settings…")
            settings.click()
            for _ in range(4):       # get, update (stale), get again, update
                self.settle(self.model)
                self.drain()
        updates = [body for path, body in self.parity_calls() if path == "worlds/update"]
        self.assertEqual(len(updates), 2)
        self.assertEqual(updates[0], {"worldId": WORLD, "expectedRevision": 3, "settings": {"MaxPlayers": 12},
                                      "mods": [{"id": "731604991", "label": "Structures Plus", "enabled": False}]})
        self.assertIn("Settings saved", [toast[0] for toast in self.toasts])
        # Delete asks for the world's name.
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Accepted):
            card.delete(summary)
        self.settle(self.model)
        self.assertNotIn("worlds/delete", [path for path, _ in self.parity_calls()])   # name not typed

        def typed(dialog):
            dialog.findChildren(QLineEdit)[0].setText("Crew Ragnarok")
            return Dialog.DialogCode.Accepted

        with patch.object(Dialog, "exec", typed):
            card.delete(summary)
        self.settle(self.model)
        self.assertIn(("worlds/delete", {"worldId": WORLD, "confirmName": "Crew Ragnarok"}), self.parity_calls())
        self.model.session.app_parity = False
        view.refresh()
        self.assertFalse(card.isVisibleTo(view))

    def test_friends_find_remove_block_and_crews_are_managed_here(self):
        from sharever_connect.components import Dialog
        from sharever_connect.social import Crew

        window = self.parity_window()
        self.fake.crew_list = (Crew(CREW, "Night Raiders", "owner", (Person(ME, "Me", "me", "owner"),
                                                                      Person(ALEX, "Alex", "alex", "member"))),)
        self.fake.answers = {"social/search": {"players": [
            {"userId": BEA, "displayName": "Bea", "handle": "bea", "isFriend": True, "pending": None},
            {"userId": "u9", "displayName": "Dan", "handle": "dan", "isFriend": False, "pending": None}]},
            "social/friend-remove": {"ok": True}, "social/block": {"ok": True},
            "crews/invite": {"inviteCode": "ab12cd34ef"}, "crews/kick": {"ok": True}, "crews/create": {"crewId": "c2"},
            "social/blocked": {"blocked": []}}
        page = self.friends_page()
        self.assertTrue(page.find.isVisibleTo(page))
        page.handle.setText("@b")
        page.find.click()
        self.settle(self.model)
        self.assertEqual(page.add_note.text(), "Type at least 2 letters of their handle.")
        self.assertNotIn("social/search", [path for path, _ in self.parity_calls()])   # nothing sent
        page.handle.setText("da")
        page.find.click()
        self.settle(self.model)
        self.drain()
        self.assertIn(("social/search", {"query": "da"}), self.parity_calls())
        add, = self.buttons(page, "Add")                    # Bea is a friend already: only Dan has Add
        add.click()
        self.settle(self.model)
        self.assertIn(("request_friend", "dan"), self.fake.calls)
        more = [b for b in self.buttons(page, "More") if b.accessibleName() == "More for Alex"][0]
        remove, block = more.menu().actions()
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Accepted):
            remove.trigger()
            self.settle(self.model)
            block.trigger()
            self.settle(self.model)
        self.assertIn(("social/friend-remove", {"userId": ALEX}), self.parity_calls())
        self.assertIn(("social/block", {"userId": ALEX}), self.parity_calls())
        manage, = self.buttons(page, "Manage")
        actions = {action.text(): action for action in manage.menu().actions() if action.text()}
        self.assertEqual(set(actions), {"Invite code…", "Members…", "Delete crew…"})
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Rejected):
            actions["Invite code…"].trigger()
            self.settle(self.model)
        self.assertIn(("crews/invite", {"crewId": CREW}), self.parity_calls())
        page.crew_name.setText("  Second   crew ")
        page.make_crew.click()
        self.settle(self.model)
        self.assertIn(("crews/create", {"name": "Second crew"}), self.parity_calls())
        self.model.session.app_parity = False
        page.render()
        self.drain()
        self.assertFalse(page.find.isVisibleTo(page))
        self.assertEqual(self.buttons(page, "Manage"), [])

    def test_settings_profile_and_pcs_with_a_plain_warning_for_this_pc(self):
        from sharever_connect.components import Dialog
        from sharever_connect.views.common import SETTINGS

        window = self.parity_window()
        self.fake.answers = {
            "account/profile": {"displayName": "Alex", "handle": "alex", "appearOffline": False, "hostOptOut": False},
            "devices/list": {"devices": [
                {"deviceId": "d1", "name": "Gaming PC", "isThisDevice": True, "online": True, "agentVersion": "0.3.8"},
                {"deviceId": "d2", "name": "Laptop", "isThisDevice": False, "online": False,
                 "lastSeenAt": "2026-12-07T20:00:00+00:00"}]},
            "account/profile-set": [SocialError("conflict", 409), {"ok": True}], "devices/revoke": {"ok": True}}
        window.nav[SETTINGS].click()
        self.settle(self.model)
        self.drain()
        account = window.views[SETTINGS].account_card
        self.assertTrue(account.isVisibleTo(window.views[SETTINGS]))
        self.assertEqual(account.handle.text(), "alex")
        account.handle.setText("Bad Name")
        account.save.click()
        self.assertIn("lowercase", account.note.text())
        account.handle.setText("alex_2")
        account.save.click()
        self.settle(self.model)
        self.assertEqual(account.note.text(), "That handle is taken. Try another one.")
        account.save.click()
        self.settle(self.model)
        self.assertIn(("account/profile-set", {"handle": "alex_2"}), self.parity_calls())
        this_pc = [b for b in self.buttons(account, "Remove") if b.accessibleName() == "Remove Gaming PC"][0]
        shown = []

        def answer(dialog):
            shown.append(dialog.heading.text())
            return Dialog.DialogCode.Rejected

        with patch.object(Dialog, "exec", answer):
            this_pc.click()
        self.assertEqual(shown, ["Remove this PC?"])
        self.assertNotIn("devices/revoke", [path for path, _ in self.parity_calls()])
        laptop = [b for b in self.buttons(account, "Remove") if b.accessibleName() == "Remove Laptop"][0]
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Accepted):
            laptop.click()
        self.settle(self.model)
        self.assertIn(("devices/revoke", {"deviceId": "d2"}), self.parity_calls())

    def test_appear_offline_switch_by_the_name(self):
        window = self.make(minor=5)
        window.update_account()
        self.assertFalse(window.offline.isVisibleTo(window))
        self.model.session.site_minor = 6
        self.model.session.appear_offline = True
        window.update_account()
        self.assertTrue(window.offline.isVisibleTo(window))
        self.assertTrue(window.offline.isChecked())
        window.offline.click()                       # back to visible
        self.assertFalse(window.offline.isEnabled())
        self.settle(self.model)
        self.assertEqual(self.fake.calls[-1], ("set_appear_offline", False))
        self.assertIs(self.model.session.appear_offline, False)
        self.assertFalse(window.offline.isChecked())
        self.assertTrue(window.offline.isEnabled())

    def test_invite_friends_from_a_web_worlds_menu(self):
        from sharever_connect.views.common import WORLDS
        from sharever_connect.views.worlds import InviteDialog

        window = self.make()
        self.model.refresh()
        self.settle(self.model)
        web = World(WORLD_KEY, "Ragnarok", "Crew Ragnarok", "x", studio=True, managed_epoch=2)
        self.screens.hosting.web_worlds = (web,)
        self.screens.hosting.deleted_worlds = MagicMock(return_value=[])
        view = self.screens.worlds_with(window)
        menus = [item.menu() for item in view.findChildren(QPushButton) if item.text() == "More"]
        found = [(menu, action) for menu in menus for action in menu.actions() if action.text() == "Invite friends…"]
        self.assertEqual(len(found), 1)
        menu, action = found[0]
        actions = [action]   # only the world from sharever.app
        self.assertTrue(actions[0].isEnabled())

        dialog = InviteDialog(window, self.model, web)
        self.addCleanup(dialog.deleteLater)
        self.settle(self.model)
        self.drain()
        self.assertIn(("members", WORLD), self.fake.calls)
        boxes = dialog.findChildren(QCheckBox)
        self.assertEqual([box.text() for box in boxes if box.isVisibleTo(dialog)], ["Bea  @bea"])  # Alex is in
        self.assertIn("Invited friends", dialog.privacy.text())
        self.assertIn("Me (can host)", dialog.current.text())
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.boxes[BEA].setChecked(True)
        self.assertEqual(dialog.chosen(), [BEA])
        self.assertTrue(dialog.confirm_button.isEnabled())

        self.model.session.site_minor = 3
        menu.aboutToShow.emit()
        self.assertFalse(actions[0].isEnabled())
        self.assertIn("newer sharever.app", actions[0].toolTip())


if __name__ == "__main__":
    unittest.main()
