"""Friends and crews: the contract 2.4 client, the Qt model and the Friends / Invite friends UI."""

import io
import json
import time
import unittest
import urllib.error
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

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
        return ()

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
