"""Starting a world made on sharever.app from Connect (0.3.9): a world with no host yet gets this PC."""

import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sharever_connect.components import Dialog
from sharever_connect.social import SocialError
from sharever_connect.views import web_worlds
from sharever_connect.views.common import WORLDS as WORLDS_PAGE
from tests.test_found_saves import make_slot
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
        self.assertTrue(view.steps.states[0].text().startswith("In progress"))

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
        # One card says why (0.4.8: no toast besides it).
        self.assertEqual(card.start_failure["name"], "Web Island")
        self.assertIn("Only crew members whose PCs can host", card.start_failure["reason"])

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
        for reason, words in (("busy", "Only one PC can host a world at a time"), ("active", "Join it instead"),
                              (None, "running or busy on another PC")):
            with self.subTest(reason=reason):
                self.fake.claim_error = SocialError("conflict", 409, reason=reason)
                self.toasts.clear()
                card.start(FRESH)
                self.settle(self.model)
                if reason is None:
                    self.assertIn(words, card.start_failure["reason"])
                else:   # 0.4.8 TEST2: one card says why, no toast besides
                    self.assertIn(words, card.blocked["text"])
                    self.assertEqual(self.toasts, [])
                card.held.clear()

    def test_needs_latest_save_without_a_save_still_says_what_to_do(self):
        view, card = self.card(FRESH)
        self.fake.claim_error = SocialError("needs_latest_save", 409, latest=None)
        card.start(FRESH)
        self.settle(self.model)
        # 0.4.8: a wait for the save, not a failed start: no red card, one calm card. 0.4.9 (F2): Start stays on.
        self.assertIsNone(card.start_failure)
        self.assertIn("hasn’t shared its newest save yet", card.blocked["text"])
        self.assertIn("Nothing was lost", card.blocked["text"])
        self.assertTrue(card.blocked["title"].startswith("Waiting for the newest save"))
        world_id = FRESH["worldId"].lower()
        self.assertIn(world_id, card.awaiting)
        action = card.play_button(FRESH)
        self.assertEqual(action.text(), "Start")
        self.assertTrue(action.isEnabled())
        self.assertIn("Press Start again", card.blocked["text"])

    def test_a_save_that_arrives_ends_the_wait_and_can_start_by_itself(self):
        from types import SimpleNamespace
        view, card = self.card(FRESH)
        self.fake.claim_error = SocialError("needs_latest_save", 409, latest=None)
        card.start(FRESH)
        self.settle(self.model)
        world_id = FRESH["worldId"].lower()
        self.assertEqual(card.blocked["actions"][0][0], "Start it when the save arrives")
        card.blocked["actions"][0][1]()        # the player asks for a start once it is here
        self.assertTrue(card.awaiting[world_id]["auto"])
        self.assertEqual(card.blocked["actions"][0][0], "Don’t start it by itself")
        started = []
        card.start = lambda world, continue_from_last=False: started.append(world)
        card.site = {world_id: FRESH}
        card.ctx.crew = SimpleNamespace(known={world_id: {"latest": {"sha256": "ab" * 32}}},
                                        has_save=lambda wid, sha: sha == "ab" * 32)
        card.check_awaiting()
        self.assertEqual(card.awaiting, {})
        self.assertIsNone(card.blocked)
        self.assertEqual(started, [FRESH])

    def test_closing_the_wait_card_turns_start_back_on(self):
        view, card = self.card(FRESH)
        self.fake.claim_error = SocialError("needs_latest_save", 409, latest=None)
        card.start(FRESH)
        self.settle(self.model)
        card.unblock()
        self.assertEqual(card.awaiting, {})
        self.assertNotEqual(card.play_button(FRESH).text(), "Waiting for the save")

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

        def start_here(world_id, callback, continue_from_last=False, need_copy=True, latest=None):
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
            self.settle(self.model)      # sharever.app lists the world's saves first
        self.assertEqual(calls, [(WORLD, False, False), (WORLD, True, False)])
        self.assertEqual(self.toasts[-1][0], "Starting Web Island on this PC")

    def test_start_never_sticks_when_another_start_is_on_its_way(self):
        view, card = self.card({**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "member"})
        crew = MagicMock(available=True, starting=None)
        crew.copy_for.return_value = {"sha256": "a" * 64}
        crew.start_here = MagicMock(return_value=False)        # busy: no callback comes
        card.ctx.crew = crew
        card.start(card.worlds[0])
        self.settle(self.model)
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
        # A member (0.4.8: the owner himself) isn't refused: canJoin is also False while the host's
        # announce is old, and Sharever Network lists the world, so Join goes.
        self.assertTrue(join.isEnabled())

    def test_a_member_waits_for_the_host_and_a_stranger_is_told_to_ask(self):
        for role, tip in (("owner", web_worlds.HOST_AWAY), (None, web_worlds.NO_JOIN)):
            with self.subTest(role=role):
                running = {**FRESH, "status": "running", "hostDeviceId": "pc-2", "hostName": "Anna", "role": role,
                           "canJoin": False, "hostOnline": True}
                view, card = self.card(running)
                view.ctx.crew_worlds = MagicMock(worlds=MagicMock(return_value=[]), error=MagicMock(return_value=None))
                view.signature = None
                view.refresh()
                self.drain()
                join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island"]
                self.assertFalse(join.isEnabled())
                self.assertEqual(join.toolTip(), tip)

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
        self.assertEqual(self.toasts[-1][1], web_worlds.ASK_OWNER + " (code S08)")   # a failed start always has a code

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
        # 0.4.5: Start stays in its place but is off while another PC starts the world, and says why.
        self.assertEqual(self.buttons(view, "Stop"), [])
        self.assertEqual([start.isEnabled() for start in self.web_starts(view)], [False])


WORLD_ID = str(__import__("uuid").UUID(FRESH["worldId"]))


class FoundSaveTests(QtCase):
    """A save found on this PC after Connect was installed again (0.4.8: TEST2)."""

    make = SocialScreens.make
    buttons = SocialScreens.buttons
    web_starts = SocialScreens.web_starts
    drain = SocialScreens.drain
    parity_window = SocialScreens.parity_window
    card = StartTests.card
    calls = StartTests.calls

    def offer(self, world):
        view, card = self.card(world)
        folder = self.enterContext(TemporaryDirectory())
        make_slot(folder, WORLD_ID)
        card.ctx.crew = SimpleNamespace(install=lambda: folder, available=False, starting=None, fetching=None,
                                        known={}, has_save=lambda *a: False)
        card.find_saves()
        return view, card

    def test_an_owner_is_offered_the_save_and_continues_from_it(self):
        view, card = self.offer({**FRESH, "status": "draft"})
        self.assertIn(WORLD_ID, card.found)
        action = card.play_button({**FRESH, "status": "draft"})
        self.assertEqual(action.text(), "Use the save on this PC…")
        started = []
        card.start = lambda world, continue_from_last=False: started.append(continue_from_last)
        with patch("sharever_connect.views.web_worlds.confirm", return_value=True) as asked:
            card.use_found({**FRESH, "status": "draft"})
        self.assertIn("nothing is deleted", asked.call_args[0][2])
        self.assertEqual(started, [True])

    def test_not_offered_to_a_member_or_while_the_host_is_online(self):
        for world in ({**FRESH, "role": "member"}, {**FRESH, "hostDeviceId": "pc-2", "hostOnline": True},
                      {**FRESH, "status": "running"}):
            with self.subTest(world=world):
                view, card = self.offer(world)
                self.assertEqual(card.found, {})

    def test_a_site_that_refuses_says_so_and_keeps_the_save(self):
        view, card = self.offer(FRESH)
        self.fake.claim_error = SocialError("needs_latest_save", 409, latest=None)
        self.toasts.clear()
        card.start(FRESH, continue_from_last=True)
        self.settle(self.model)
        self.assertIsNone(card.start_failure)
        self.assertNotIn(WORLD_ID, card.awaiting)
        self.assertIn("can’t continue from this PC’s save yet", self.toasts[-1][0])
        self.assertIn("don’t delete it", self.toasts[-1][1])


if __name__ == "__main__":
    unittest.main()


class RowWidthTests(QtCase):
    """A crew world's row fits the window at the minimum size, at 1280 and at 1920: nothing is cut off."""

    make = SocialScreens.make
    drain = SocialScreens.drain
    parity_window = SocialScreens.parity_window

    def row_fits(self, width, height, pulling=False):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QAbstractButton, QLabel
        stopped = {**FRESH, "name": "Test123", "status": "stopped", "hostDeviceId": "pc-2", "hostName": "Test1",
                   "role": "member", "crewName": "Test123"}
        window = self.parity_window()
        crew = MagicMock(available=True, can_pull=True, starting=None, pulling=None)
        if pulling:   # Start here while the newest save comes over: its progress shows on the button
            crew.starting, crew.pulling = WORLD, (WORLD, 0.45)
            crew.status.return_value = "Newer save on Test1’s PC (3 min ago): getting it… 45%"
        crew.copy_for.return_value = None
        crew.status.return_value = "Saved on Test1’s PC · no copy for your crew yet"
        window.ctx.crew = crew
        self.fake.__class__ = ClaimingClient
        self.fake.claim_error = None
        self.fake.answers = {"worlds/list": {"worlds": [stopped]}}
        window.resize(width, height)
        window.show()
        self.addCleanup(window.hide)
        view = self.screens.worlds_with(window)
        view.web.load()
        self.settle(self.model)
        self.drain()
        window.resize(width, height)
        for _ in range(5):
            self.app.processEvents()
        window.ctx.open_view(WORLDS_PAGE)
        for _ in range(5):
            self.app.processEvents()
        if pulling:
            view.web.starting.add(WORLD)
            view.web.draw()
            for _ in range(5):
                self.app.processEvents()
            from PySide6.QtCore import QEvent
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # the rows drawn before
        wanted = "Getting save… 45%" if pulling else "Start here"
        start = [b for b in view.findChildren(QAbstractButton) if b.isVisible() and b.text() == wanted]
        self.assertEqual(len(start), 1, f"{wanted} is on the row at {width}px")
        self.assertEqual(window.width(), width)
        right = window.width()   # the window's own edge: a page wider than its window is cut off there
        for widget in view.findChildren(QAbstractButton) + view.findChildren(QLabel):
            if not widget.isVisible() or widget.window() is not window:
                continue
            edge = widget.mapTo(window, QPoint(widget.width(), 0)).x()
            self.assertLessEqual(edge, right, f"{type(widget).__name__} “{widget.text()[:30]}” is cut off "
                                              f"at {width}px ({edge} > {right})")
        self.assertLessEqual(view.mapTo(window, QPoint(view.width(), 0)).x(), right)
        self.hints_follow_words(view, width)
        self.save_line_opens_copies(view, window, width)
        self.controls_centred_and_apart(start[0], width)

    def save_line_opens_copies(self, view, window, width):
        """The save line is the way into Save copies: the words, then a chevron, all inside the window."""
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QAbstractButton, QLabel
        from sharever_connect.components import LinkLine
        links = [link for link in view.findChildren(LinkLine) if link.isVisible()]
        self.assertEqual([link.text() for link in links], ["Saved on Test1’s PC · no copy for your crew yet"])
        link = links[0]
        self.assertTrue(QLabel.text(link).endswith(" ›"), "the chevron ends the line")
        self.assertLessEqual(link.mapTo(window, QPoint(link.width(), 0)).x(), window.width())
        self.assertGreaterEqual(link.width(), min(link.sizeHint().width(), 160),
                                f"the save line is squeezed at {width}px ({link.width()}px)")
        self.assertFalse(any(b.text() == "Handover" for b in view.findChildren(QAbstractButton)),
                         "no separate Handover button")

    def controls_centred_and_apart(self, start, width):
        """Status, Details, More and Start share one centre line, a steady gap away from the row's words. In a
        narrow window a long status sits under the world's name instead, lined up with the words."""
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QAbstractButton
        from sharever_connect.components import LinkLine, Pill
        from sharever_connect.views.worlds import ROW_GAP
        line = start.parentWidget()
        centre = line.height() / 2
        controls = [w for w in line.findChildren(QAbstractButton) + line.findChildren(Pill)
                    if w.isVisible() and w.parentWidget() is line]
        words_left = min(w.x() for w in line.findChildren(LinkLine) if w.isVisible())
        under = [w for w in controls if isinstance(w, Pill) and abs(w.x() - words_left) <= 1]
        controls = [w for w in controls if w not in under]
        self.assertGreaterEqual(len(controls) + len(under), 4, "status, Details, More and Start")
        for widget in controls:
            middle = widget.y() + widget.height() / 2
            self.assertLessEqual(abs(middle - centre), 1.5,
                                 f"{type(widget).__name__} is off centre at {width}px ({middle} vs {centre})")
        leftmost = min(widget.x() for widget in controls)
        words = [w for w in line.findChildren(LinkLine) if w.isVisible()]
        self.assertTrue(words)
        gap = leftmost - (words[0].x() + words[0].width())
        self.assertGreaterEqual(gap, ROW_GAP - 1, f"the words come within {gap}px of the controls at {width}px")

    def hints_follow_words(self, view, width):
        """Every "?" sits right after the words it explains, never at the far edge of a wide row."""
        from sharever_connect.components import Hint, HintedText
        marks = [mark for mark in view.findChildren(Hint) if mark.isVisible()]
        for mark in marks:
            words = mark.parentWidget()
            self.assertIsInstance(words, HintedText, f"a “?” at {width}px isn’t glued to its words")
            gap = mark.x() - words.end_of_words()
            self.assertTrue(0 <= gap <= 12, f"“?” of “{words.text()[:30]}” is {gap}px from its words at {width}px")
            last = words.text_label.fontMetrics().height()
            self.assertLessEqual(abs(mark.geometry().center().y() - (words.text_label.height() - last / 2)), last,
                                 f"“?” of “{words.text()[:30]}” isn’t on the last line at {width}px")

    def test_at_the_minimum_window_size(self):
        from sharever_connect.components import TOKENS
        self.row_fits(*TOKENS["desktop"]["minimumWindow"])

    def test_at_the_minimum_window_size_while_the_save_comes_over(self):
        from sharever_connect.components import TOKENS
        self.row_fits(*TOKENS["desktop"]["minimumWindow"], pulling=True)

    def test_at_the_default_window_size(self):
        from sharever_connect.components import TOKENS
        self.row_fits(*TOKENS["desktop"]["defaultWindow"])

    def test_at_1280(self):
        self.row_fits(1280, 800)

    def test_at_1920(self):
        self.row_fits(1920, 1080)

    def test_at_1080_and_2560(self):
        self.row_fits(1080, 760)
        self.row_fits(2560, 1440)

    def test_a_hint_wraps_with_the_last_word(self):
        from sharever_connect.components import HintedText
        words = HintedText("Saved on Test1’s PC · no copy for your crew yet", "tip")
        words.show()
        self.addCleanup(words.close)
        whole = words.sizeHint().width()
        for width in (whole, whole - 10, whole // 2, 90):
            words.resize(width, words.heightForWidth(width))
            self.assertEqual(" ".join(words.lines).replace("  ", " "), words.text())
            gap = words.mark.x() - words.end_of_words()
            self.assertTrue(0 <= gap <= 12, f"{gap}px at {width}")
            self.assertLessEqual(words.mark.geometry().right(), width, f"“?” past the edge at {width}")
        words.resize(whole - 10, words.heightForWidth(whole - 10))
        self.assertEqual(len(words.lines), 2, "the last word and its “?” go to the next line together")
        self.assertEqual(words.lines[-1], "yet")
