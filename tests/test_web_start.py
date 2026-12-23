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
        # Continuing from an older copy is the owner's or an admin's call (sharever.app, 20 Dec).
        view, card = self.card({**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "hostOnline": False,
                                "role": "admin"})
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
        self.fake.answers["worlds/snapshots"] = {"snapshots": []}
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Accepted):
            card.start(card.worlds[0])
            self.settle(self.model)      # sharever.app lists the world's saves first
        self.assertEqual(calls, [(WORLD, False, False), (WORLD, True, False)])
        self.assertEqual(self.toasts[-1][0], "Starting Web Island on this PC")

    def test_a_member_is_never_offered_to_continue_from_an_older_copy(self):
        view, card = self.card({**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "member"})
        crew = MagicMock(available=True, starting=None)
        crew.copy_for.return_value = {"sha256": "a" * 64}
        calls = []

        def start_here(world_id, callback, continue_from_last=False, need_copy=True, latest=None):
            calls.append(continue_from_last)
            callback(None, "Your copy isn’t the world’s newest save yet.", "needs_latest_save")

        crew.start_here = start_here
        self.screens.window = None
        card.ctx.crew = crew
        self.fake.answers["worlds/snapshots"] = {"snapshots": []}
        with patch("sharever_connect.views.web_worlds.confirm", return_value=True) as asked:
            card.start(card.worlds[0])
            self.settle(self.model)
        asked.assert_not_called()
        self.assertEqual(calls, [False], "waits for the newest save instead")

    def test_the_offer_says_how_much_play_is_lost(self):
        crew = SimpleNamespace(copy_for=lambda world_id: {"savedAt": "2026-12-20T10:00:00Z"},
                               known={WORLD.lower(): {"latest": {"savedAt": "2026-12-20T13:00:00Z"},
                                                      "host": "Bence’s PC"}})
        words = web_worlds.lost_words(SimpleNamespace(crew=crew), WORLD)
        self.assertIn("The newest save, on Bence’s PC, is 3 hours newer.", words)
        self.assertIn("Everyone loses that progress, and it can’t be undone.", words)
        crew.known = {}
        self.assertEqual(web_worlds.lost_words(SimpleNamespace(crew=crew), WORLD),
                         "Anything played after your copy was made is lost. Everyone loses that progress, "
                         "and it can’t be undone.")
        self.assertEqual([web_worlds.gap_words(s) for s in (60, 7200, 86400 * 2)], ["1 minute", "2 hours", "2 days"])

    def test_without_the_list_of_saves_nothing_starts_from_this_pcs_copy(self):
        """Handover safety (20 Dec): worlds/snapshots failing, or no host listed, used to start from this PC's
        copy, which may be older than the world's newest save. Now nothing is put in place."""
        for world in ({**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "member"},
                      {**FRESH, "status": "stopped", "hostDeviceId": None, "role": "owner"}):
            with self.subTest(host=world["hostDeviceId"]):
                view, card = self.card(world)
                crew = MagicMock(available=True, starting=None)
                calls = []
                crew.start_here = lambda *a, **k: calls.append(a) or True
                self.screens.window = None
                card.ctx.crew = crew
                self.fake.answers.pop("worlds/snapshots", None)   # the list can't be read
                with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Accepted):
                    card.start(card.worlds[0])
                    self.settle(self.model)
                self.assertEqual(calls, [], "no copy is put in place without the list")
                self.assertEqual(self.toasts[-1][1], web_worlds.SAVES_UNCHECKED)
                self.assertNotIn(WORLD, card.starting)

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

    def test_can_join_false_without_a_reason_never_guesses_one(self):
        # 21 Dec: for a day sharever.app sent canJoin false for every world, with no reason. Join is off, and its
        # words say only what is known: no "ask its owner to add you", no blame on the host, Sharever Network or
        # this PC, and the button comes back by itself once canJoin is true.
        from sharever_connect.views.state import CrewWorld
        listed = [CrewWorld(WORLD, "Web Island", "Anna", True, "TheIsland", (7777, 27015))]
        for role in (None, ""):
            with self.subTest(role=role):
                running = {**FRESH, "status": "running", "hostDeviceId": "pc-2", "hostName": "Anna", "role": role,
                           "canJoin": False, "hostOnline": False}
                view, card = self.card(running)
                view.ctx.crew_worlds = MagicMock(worlds=MagicMock(return_value=listed),
                                                 error=MagicMock(return_value=None))
                view.signature = None
                view.refresh()
                self.drain()
                join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island"]
                self.assertFalse(join.isEnabled())
                tip = join.toolTip().casefold()
                for guess in ("add you", "invite", "owner", "offline", "isn’t online", "not online", "network",
                              "firewall", "this pc"):
                    self.assertNotIn(guess, tip)
                self.assertIn("right now", tip)
                view.web.site[WORLD] = {**running, "canJoin": True, "hostOnline": True}
                view.web.worlds = [view.web.site[WORLD]]
                view.signature = None
                view.refresh()
                self.drain()
                join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island"]
                self.assertTrue(join.isEnabled())

    def test_the_list_logs_host_and_join_counts_once_per_change_without_ids(self):
        worlds = [{**FRESH, "status": "running", "hostOnline": True, "canJoin": False},
                  {**FRESH, "worldId": "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee", "status": "stopped", "hostOnline": False}]
        self.assertEqual(web_worlds.join_summary(worlds), "2 worlds, 1 running, hostOnline 1/1/0, canJoin 0/1/1")
        self.assertEqual(web_worlds.join_summary([]), "0 worlds, 0 running, hostOnline 0/0/0, canJoin 0/0/0")
        with self.assertLogs(web_worlds.log, "INFO") as logs:
            view, card = self.card(*worlds)
            card.loaded_at = 0
            card.load()
            self.settle(self.model)
            self.drain()
        lines = [line for line in logs.output if "worlds/list:" in line]
        self.assertEqual(len(lines), 1)   # the second, unchanged read logs nothing
        self.assertNotIn(WORLD[:8], lines[0])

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
        stop, = [a for b in self.buttons(view, "More") for a in b.popup_menu.actions() if a.text().startswith("Stop")]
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
        self.assertEqual([a.text() for a in more.popup_menu.actions()],
                         ["Change picture…"])   # players can't stop; no link out to sharever.app (build12)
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
        from tests.test_ui import settle_reads
        settle_reads(self.app)   # the saves are looked for on a thread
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
        window.page_enter.tween.finish()   # a list drawn during the fade waits for its end
        for _ in range(5):
            self.app.processEvents()
        if pulling:
            view.web.starting.add(WORLD)
            view.web.draw()
            for _ in range(5):
                self.app.processEvents()
            from tests.test_ui import settle_reads
            settle_reads(self.app)   # the rows are drawn once nothing moves (frame_clock.when_idle)
            from PySide6.QtCore import QEvent
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # the rows drawn before
        wanted = "Getting save… 45%" if pulling else "Start here"
        # build13: the card shows no button; its main action (the page's big button) is still there.
        start = [b for b in view.findChildren(QAbstractButton) if b.property("cardHidden") and b.text() == wanted]
        self.assertEqual(len(start), 1, f"{wanted} is the world's main action at {width}px")
        self.assertFalse([b for b in view.findChildren(QAbstractButton) if b.property("cardHidden") and
                          b.isVisible()], "no button shows on a card")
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
        self.save_line_is_plain_words(view, window, width)
        self.controls_centred_and_apart(start[0], width)

    def save_line_is_plain_words(self, view, window, width):
        """The save line says where the save is and opens nothing (the owner, build12): no link, no chevron, all
        inside the window."""
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtWidgets import QAbstractButton, QLabel
        from sharever_connect.components import LinkLine
        self.assertEqual([link for link in view.findChildren(LinkLine) if link.isVisible()], [])
        lines = [line for line in view.findChildren(QLabel) if line.isVisible()
                 and line.text().startswith("Saved on Test1’s PC")]
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertNotIn("›", line.text())
        self.assertTrue(line.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertLessEqual(line.mapTo(window, QPoint(line.width(), 0)).x(), window.width())
        self.assertGreaterEqual(line.width(), min(line.sizeHint().width(), 160),
                                f"the save line is squeezed at {width}px ({line.width()}px)")
        self.assertFalse(any(b.text() == "Handover" for b in view.findChildren(QAbstractButton)),
                         "no separate Handover button")

    def controls_centred_and_apart(self, start, width):
        """A world card (build13 feedback): no buttons on it, the whole card opens the world's page; its words
        show whole and the state tag sits by the name."""
        from PySide6.QtWidgets import QAbstractButton
        from sharever_connect.components import Pill
        line = start.parentWidget()
        controls = [w for w in line.findChildren(QAbstractButton) if w.isVisible() and w.parentWidget() is line]
        self.assertEqual(controls, [], f"no button on the card at {width}px")
        from PySide6.QtWidgets import QLabel
        words = [w for w in line.findChildren(QLabel) if w.isVisible() and w.text().startswith("Saved on Test1’s PC")]
        self.assertTrue(words)
        self.assertLessEqual(words[-1].y() + words[-1].height(), line.height(),
                             f"the words run past the card at {width}px")
        self.assertTrue([w for w in line.findChildren(Pill) if w.isVisible()], "the state tag")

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
