"""Starting a world made on sharever.app from Connect (0.3.9): a world with no host yet gets this PC."""

import unittest
from unittest.mock import MagicMock, patch

from sharever_connect.components import Dialog
from sharever_connect.social import SocialError
from sharever_connect.views import web_worlds
from tests.test_social import RUN, WORLD, FakeClient, QtCase, ScreenTests as SocialScreens


class ClaimingClient(FakeClient):
    def __init__(self):
        super().__init__()
        self.claim_error = None

    def claim_host(self, world_id, key, continue_from_last=False):
        self._call("claim_host", world_id, continue_from_last)
        if self.claim_error is not None:
            raise self.claim_error
        return 7


FRESH = {"worldId": WORLD, "name": "Web Island", "mapId": "TheIsland", "status": "not_started", "role": "owner",
         "hostDeviceId": None, "hostIsThisDevice": False, "revision": 1}


class StartTests(QtCase):
    make = SocialScreens.make
    buttons = SocialScreens.buttons
    web_starts = SocialScreens.web_starts
    drain = SocialScreens.drain
    parity_window = SocialScreens.parity_window

    def card(self, *worlds):
        window = self.parity_window()
        self.fake.__class__ = ClaimingClient
        self.fake.claim_error = None
        self.fake.answers = {"worlds/list": {"worlds": list(worlds)}}
        view = self.screens.worlds_with(window)
        card = view.web
        card.load()
        self.settle(self.model)
        self.drain()
        return view, card

    def calls(self, name):
        return [call[1:] for call in self.fake.calls if call[0] == name]

    def test_the_plan_follows_the_host(self):
        ctx = MagicMock()
        ctx.preparation.busy, ctx.preparation.ready = False, True
        ctx.hosting.busy = False
        ctx.hosting.active.return_value = False
        ctx.social.session.host_opt_out = False
        ctx.crew = None
        self.assertEqual(web_worlds.start_plan(ctx, FRESH), ("here", ""))
        self.assertEqual(web_worlds.start_plan(ctx, {**FRESH, "status": "stopped", "hostDeviceId": "pc-2"}),
                         ("request", ""))
        self.assertEqual(web_worlds.start_plan(ctx, {**FRESH, "status": "host_offline", "hostDeviceId": "pc-2"}),
                         ("here", ""))
        self.assertEqual(web_worlds.start_plan(ctx, {**FRESH, "hostIsThisDevice": True, "hostDeviceId": "me"}),
                         ("request", ""))
        self.assertEqual(web_worlds.start_plan(ctx, {**FRESH, "status": "running"}), (None, ""))
        member = {**FRESH, "role": "member", "status": "stopped", "hostDeviceId": "pc-2"}
        self.assertEqual(web_worlds.start_plan(ctx, member), ("ask", web_worlds.ASK_OWNER))
        ctx.crew = MagicMock(available=True, can_pull=False)
        ctx.crew.copy_for.return_value = {"sha256": "a" * 64}
        self.assertEqual(web_worlds.start_plan(ctx, member), ("here", ""))   # a copy here: continue it here
        ctx.crew.copy_for.return_value = None
        self.assertEqual(web_worlds.start_plan(ctx, member)[0], "ask")
        ctx.crew.can_pull = True    # no copy, but the newest save can come from an online crew PC
        self.assertEqual(web_worlds.start_plan(ctx, member), ("here", ""))
        ctx.crew = None
        ctx.preparation.ready = False
        self.assertIn("Download the ARK server files", web_worlds.start_plan(ctx, FRESH)[1])
        ctx.preparation.ready = True
        ctx.social.session.host_opt_out = True
        self.assertIn("Don’t host on my PCs", web_worlds.start_plan(ctx, FRESH)[1])
        ctx.social.session.host_opt_out = False
        ctx.hosting.active.return_value = True
        self.assertIn("Save and stop the world running", web_worlds.start_plan(ctx, FRESH)[1])

    def test_a_world_with_no_host_is_started_on_this_pc(self):
        view, card = self.card(FRESH)
        start, = self.web_starts(view)
        self.assertIn("This PC becomes the host", start.toolTip())
        start.click()
        self.assertTrue(self.buttons(view, "Starting…") or WORLD in card.starting)
        self.settle(self.model)
        self.drain()
        self.assertEqual(self.calls("claim_host"), [(WORLD, False)])
        self.assertEqual(self.calls("request_world"), [])
        self.assertEqual(self.toasts[-1][0], "Starting Web Island on this PC")
        self.assertNotIn(WORLD, card.starting)
        # The start card shows at once and stays while sharever.app sends the start here.
        self.assertFalse(view.steps.widget.isHidden())
        self.assertEqual(view.steps.title.text(), "Starting Web Island")
        self.assertEqual(view.steps.states[0].text(), "Now")

    def test_a_world_with_a_host_is_sent_to_it(self):
        view, card = self.card({**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "hostName": "Anna"})
        start, = self.web_starts(view)
        start.click()
        self.settle(self.model)
        self.assertEqual(self.calls("claim_host"), [])
        self.assertEqual(self.calls("request_world")[0][:2], (WORLD, "start"))
        self.assertEqual(self.toasts[-1][0], "Starting Web Island")
        self.assertTrue(view.steps.widget.isHidden())   # it starts on Anna's PC, not here

    def test_a_refusal_says_why(self):
        view, card = self.card(FRESH)
        self.fake.claim_error = SocialError("forbidden", 403)
        card.start(FRESH)
        self.settle(self.model)
        self.assertEqual(self.toasts[-1][0], "Couldn’t start Web Island")
        self.assertIn("Only crew members whose PCs can host", self.toasts[-1][1])

    def test_a_pc_that_cant_host_says_so_and_asks_nothing(self):
        view, card = self.card(FRESH)
        self.screens.prep.busy = True
        card.start(FRESH)
        self.settle(self.model)
        self.assertEqual(self.calls("claim_host"), [])
        self.assertEqual(self.toasts[-1][0], "Web Island can’t start on this PC yet")
        self.assertIn("Wait for the ARK server files", self.toasts[-1][1])

    def test_a_conflict_says_busy_or_running_elsewhere(self):
        view, card = self.card(FRESH)
        for reason, words in (("busy", "starting or stopping right now"), ("active", "Join it instead"),
                              (None, "running or busy on another PC")):
            with self.subTest(reason=reason):
                self.fake.claim_error = SocialError("conflict", 409, reason=reason)
                card.start(FRESH)
                self.settle(self.model)
                self.assertIn(words, self.toasts[-1][1])

    def test_needs_latest_save_without_a_save_still_says_what_to_do(self):
        view, card = self.card(FRESH)
        self.fake.claim_error = SocialError("needs_latest_save", 409, latest=None)
        card.start(FRESH)
        self.settle(self.model)
        self.assertIn("hasn’t shared its newest save yet", self.toasts[-1][1])

    def test_the_reason_is_read_from_the_sites_answer(self):
        import io
        import json
        import urllib.error
        from sharever_connect.social import SocialClient

        def opener(request, timeout=None):
            body = {"error": "conflict", "reason": "active", "latest": None}
            raise urllib.error.HTTPError(request.full_url, 409, "conflict", {}, io.BytesIO(json.dumps(body).encode()))

        client = SocialClient("https://sharever.app", lambda: "token", opener)
        with self.assertRaises(SocialError) as caught:
            client.claim_host(WORLD, "k" * 32)
        self.assertEqual((caught.exception.code, caught.exception.reason, caught.exception.latest),
                         ("conflict", "active", None))
        self.assertIsNone(SocialError("conflict", 409, reason="something-new").reason)

    def test_the_crew_path_brings_in_a_copy_or_the_latest_save(self):
        view, card = self.card({**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "member"})
        crew = MagicMock(available=True, starting=None)
        crew.copy_for.return_value = {"sha256": "a" * 64}
        calls = []

        def start_here(world_id, callback, continue_from_last=False, need_copy=True):
            calls.append((world_id, continue_from_last, need_copy))
            if not continue_from_last:
                callback(None, "Your copy isn’t the world’s newest save yet.", "needs_latest_save")
            else:
                callback(7, None, None)

        crew.start_here = start_here
        self.screens.window = None
        card.ctx.crew = crew
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Accepted):
            card.start(card.worlds[0])
        self.assertEqual(calls, [(WORLD, False, False), (WORLD, True, False)])
        self.assertEqual(self.toasts[-1][0], "Starting Web Island on this PC")

    def test_start_never_sticks_when_another_start_is_on_its_way(self):
        view, card = self.card({**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "member"})
        crew = MagicMock(available=True, starting=None)
        crew.copy_for.return_value = {"sha256": "a" * 64}
        crew.start_here = MagicMock(return_value=False)        # busy: no callback comes
        card.ctx.crew = crew
        card.start(card.worlds[0])
        self.assertEqual(card.starting, set())
        self.assertEqual(self.toasts[-1][0], "Couldn’t start Web Island yet")

    def test_offline_means_no_hosting_and_no_joining(self):
        from sharever_connect.views.state import OFFLINE_HOST, OFFLINE_JOIN, CrewWorld, appearing_offline
        running = {**FRESH, "status": "running", "hostDeviceId": "pc-2", "hostName": "Anna", "role": "player"}
        view, card = self.card(running, {**FRESH, "worldId": "e" * 8 + "-eeee-eeee-eeee-" + "e" * 12,
                                         "name": "Empty", "status": "not_started"})
        view.ctx.crew_worlds = MagicMock(worlds=MagicMock(return_value=[
            CrewWorld(WORLD, "Web Island", "Anna", True, "TheIsland", (7777, 27015))]), error=MagicMock(return_value=None))
        self.model.session.appear_offline = True
        self.assertTrue(appearing_offline(view.ctx))
        self.assertEqual(web_worlds.host_blocked_reason(view.ctx), OFFLINE_HOST)
        view.signature = None
        view.refresh()
        self.drain()
        join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island"]
        self.assertFalse(join.isEnabled())
        self.assertEqual(join.toolTip(), OFFLINE_JOIN)

    def test_the_sites_can_join_answer_is_respected(self):
        from sharever_connect.views.state import CrewWorld
        running = {**FRESH, "status": "running", "hostDeviceId": "pc-2", "hostName": "Anna", "role": "player",
                   "canJoin": False, "hostOnline": True}          # 2.10 fields: extra keys are fine
        view, card = self.card(running)
        view.ctx.crew_worlds = MagicMock(worlds=MagicMock(return_value=[
            CrewWorld(WORLD, "Web Island", "Anna", True, "TheIsland", (7777, 27015))]), error=MagicMock(return_value=None))
        view.signature = None
        view.refresh()
        self.drain()
        join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island"]
        self.assertFalse(join.isEnabled())
        self.assertEqual(join.toolTip(), web_worlds.NO_JOIN)

    def test_a_host_the_site_reports_offline_can_be_continued_here(self):
        world = {**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "owner", "hostOnline": False}
        self.assertEqual(web_worlds.start_plan(None, world)[0], "here")
        self.assertEqual(web_worlds.start_plan(None, {**world, "hostOnline": True})[0], "request")

    def test_a_viewer_is_never_offered_start_here(self):
        viewer = {**FRESH, "status": "host_offline", "hostDeviceId": "pc-2", "role": "viewer"}
        self.assertEqual(web_worlds.start_plan(None, viewer), ("ask", web_worlds.ASK_HOST))

    def test_a_plain_member_is_told_to_ask_the_owner(self):
        member = {**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "member"}
        view, card = self.card(member)
        start, = self.web_starts(view)
        self.assertFalse(start.isEnabled())
        self.assertEqual(start.toolTip(), web_worlds.ASK_OWNER)
        card.start(member)
        self.assertEqual(self.calls("request_world"), [])
        self.assertEqual(self.toasts[-1][1], web_worlds.ASK_OWNER)

    def test_a_403_on_start_asks_the_owner(self):
        view, card = self.card({**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "admin"})
        self.fake.fail["request_world"] = SocialError("forbidden", 403)
        card.start(card.worlds[0])
        self.settle(self.model)
        self.assertEqual(self.toasts[-1][1], web_worlds.ASK_OWNER)

    def test_a_running_world_can_be_stopped_after_a_yes(self):
        running = {**FRESH, "status": "running", "hostDeviceId": "pc-2", "hostName": "Anna"}
        view, card = self.card(running)
        self.assertEqual(self.web_starts(view) + self.buttons(view, "Stop"), [])
        stop, = [a for b in self.buttons(view, "More") for a in b.menu().actions() if a.text().startswith("Stop")]
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Rejected):
            stop.trigger()
        self.assertEqual(self.calls("request_world"), [])
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Accepted):
            stop.trigger()
        self.settle(self.model)
        self.assertEqual(self.calls("request_world")[0][:2], (WORLD, "stop"))
        self.assertEqual(self.toasts[-1][0], "Stopping Web Island")

    def test_a_world_running_on_a_friends_pc_offers_join(self):
        from sharever_connect.views.state import CrewWorld
        running = {**FRESH, "status": "running", "hostDeviceId": "pc-2", "hostName": "Anna", "role": "player"}
        view, card = self.card(running)
        join, = self.buttons(view, "Join")
        self.assertFalse(join.isEnabled())          # not announced on Sharever Network yet
        more, = [b for b in self.buttons(view, "More") if b.accessibleName() == "More for Web Island"]
        self.assertEqual([a.text() for a in more.menu().actions()], ["Manage on sharever.app"])   # players can't stop
        world = CrewWorld(WORLD, "Web Island", "Anna", True, "TheIsland", (7777, 27015))
        view.ctx.crew_worlds = MagicMock(worlds=MagicMock(return_value=[world]), error=MagicMock(return_value=None))
        joined = []
        view.ctx.hosting.joining = False
        view.ctx.hosting.request_join_friend = lambda target: joined.append(target) or True
        view.refresh()
        self.drain()
        join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island"]
        self.assertTrue(join.isEnabled())
        join.click()
        self.assertEqual([t.world for t in joined], [WORLD])

    def test_starting_and_stopping_worlds_show_no_button(self):
        view, card = self.card({**FRESH, "status": "starting", "hostDeviceId": "pc-2"})
        self.assertEqual(self.web_starts(view) + self.buttons(view, "Stop"), [])


if __name__ == "__main__":
    unittest.main()
