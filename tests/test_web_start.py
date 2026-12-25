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
from tests import test_social   # by its module: a test class imported by name runs again here
from tests.test_social import RUN, WORLD, FakeClient, QtCase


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
    make = test_social.ScreenTests.make
    buttons = test_social.ScreenTests.buttons
    web_starts = test_social.ScreenTests.web_starts
    drain = test_social.ScreenTests.drain
    parity_window = test_social.ScreenTests.parity_window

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
        away = {**FRESH, "status": "stopped", "hostDeviceId": "pc-2"}
        self.assertEqual(web_worlds.start_plan(ctx, away), ("here", web_worlds.STILL_CONNECTING))   # no way to its save
        ctx.crew = MagicMock(available=True, can_pull=True)
        ctx.crew.copy_for.return_value = None
        self.assertEqual(web_worlds.start_plan(ctx, away), ("here", ""))   # never asked of the other PC
        ctx.crew = None
        self.assertEqual(web_worlds.start_plan(ctx, {**FRESH, "status": "host_offline", "hostDeviceId": "pc-2"}),
                         ("here", ""))
        self.assertEqual(web_worlds.start_plan(ctx, {**FRESH, "hostIsThisDevice": True, "hostDeviceId": "me"}),
                         ("request", ""))
        ctx.social.session.appear_offline = True   # Offline: this PC hosts nothing, asked for here or at sharever.app
        for world in (FRESH, {**FRESH, "hostIsThisDevice": True, "hostDeviceId": "me"}):
            self.assertEqual(web_worlds.start_plan(ctx, world)[1], web_worlds.OFFLINE_HOST)
        ctx.social.session.appear_offline = False
        self.assertEqual(web_worlds.start_plan(ctx, {**FRESH, "status": "running"}), (None, ""))
        member = {**FRESH, "role": "member", "status": "stopped", "hostDeviceId": "pc-2", "crewName": "Crew"}
        self.assertEqual(web_worlds.start_plan(ctx, member), ("here", web_worlds.STILL_CONNECTING))
        mine = {**member, "hostIsThisDevice": True, "hostDeviceId": "me"}
        ctx.crew = MagicMock(available=True, can_pull=True)
        self.assertEqual(web_worlds.start_plan(ctx, mine), ("here", ""))   # sharever.app takes a claim from a member
        self.assertEqual(web_worlds.start_plan(ctx, {**mine, "siteStatus": "error"}), ("request", ""))
        ctx.crew = MagicMock(available=True, can_pull=False)
        ctx.crew.copy_for.return_value = {"sha256": "a" * 64}
        self.assertEqual(web_worlds.start_plan(ctx, member), ("here", ""))   # a copy here: continue it here
        ctx.crew.copy_for.return_value = None
        self.assertEqual(web_worlds.start_plan(ctx, member), ("here", web_worlds.STILL_CONNECTING))
        ctx.crew.can_pull = True    # no copy, but the newest save can come from an online crew PC
        self.assertEqual(web_worlds.start_plan(ctx, member), ("here", ""))
        ctx.crew = None
        ctx.preparation.ready = False
        self.assertIn("Download the ARK server files", web_worlds.start_plan(ctx, FRESH)[1])
        ctx.preparation.ready = True
        ctx.social.session.host_opt_out = True
        self.assertIn("Turn on “Let my PCs host crew worlds” in Settings", web_worlds.start_plan(ctx, FRESH)[1])
        ctx.social.session.host_opt_out = False
        ctx.hosting.active.return_value = True
        self.assertIn("Save and stop the world running", web_worlds.start_plan(ctx, FRESH)[1])

    def test_start_is_off_while_another_world_runs_here(self):
        """0.5.6: it could only be refused, with a message that passed by on the page the press had opened."""
        view, card = self.card(FRESH)
        self.assertTrue(card.play_button(FRESH).isEnabled())
        with patch.object(card.ctx.hosting, "active", return_value=True):
            start = card.play_button(FRESH)
        self.assertEqual((start.text(), start.isEnabled()), ("Start", False))
        self.assertEqual(start.property("why"), web_worlds.ONE_AT_A_TIME)

    def test_a_world_with_no_host_is_started_on_this_pc(self):
        view, card = self.card(FRESH)
        start, = self.web_starts(view)
        self.assertIn("on this PC", start.toolTip())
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

    def test_a_world_another_pc_hosted_last_starts_on_this_one(self):
        """25 Dec, his rule: Start always means this PC, also while the friend's PC that hosted it is on."""
        world = {**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "hostName": "Anna", "crewName": "Test crew",
                 "hostOnline": True}
        view, card = self.card(world)
        card.ctx.crew = None          # no way to Anna's PC: said, and nothing goes out
        card.start(world)
        self.assertEqual((self.calls("claim_host"), self.calls("request_world")), ([], []))
        self.assertEqual(self.toasts[-1][1], web_worlds.STILL_CONNECTING)
        sent = self.crew(card)
        self.assertEqual(card.play_button(world).text(), "Start")
        self.assertIn("newest save", card.play_button(world).toolTip())
        card.start(world)
        self.settle(self.model)
        self.assertEqual((sent, self.calls("request_world")), ([WORLD], []))   # the crew's way: newest save, then a claim
        self.assertIn(WORLD, card.asked_here())

    def test_a_host_without_the_save_never_starts_the_world_anew(self):
        """25 Dec review: removed from this PC and deleted for good, then started here, its host: it began empty, and that
        became the newest save."""
        world = {**FRESH, "status": "stopped", "hostDeviceId": "me", "hostIsThisDevice": True}
        view, card = self.card(world)
        card.ctx.hosting.keeps_save_of = lambda world_id: False
        card.ctx.crew = None
        card.start(world)
        self.assertEqual((self.calls("claim_host"), self.calls("request_world")), ([], []))
        self.assertEqual(self.toasts[-1][1], web_worlds.STILL_CONNECTING)
        sent = self.crew(card)
        self.fake.answers["worlds/snapshots"] = {"snapshots": [{"sha256": "", "role": "source"}]}   # none it can name
        card.start(world)
        self.settle(self.model)
        self.assertEqual((sent, self.toasts[-1][1]), ([], web_worlds.SAVES_UNCHECKED))
        self.fake.answers["worlds/snapshots"] = {"snapshots": [
            {"sha256": "b" * 64, "sizeBytes": 5, "hostEpoch": 3, "role": "source", "available": True}]}
        card.start(world)
        self.settle(self.model)
        self.assertEqual((sent, self.calls("request_world")), ([WORLD], []))   # the newest save first, from the crew
        self.assertEqual(card.ctx.crew.start_here.call_args.kwargs["latest"]["sha256"], "b" * 64)

    def test_a_host_with_the_save_and_a_world_never_played_start_as_before(self):
        for world, kept in (({**FRESH, "status": "stopped"}, True), (FRESH, False)):
            world = {**world, "hostDeviceId": "me", "hostIsThisDevice": True}
            view, card = self.card(world)
            card.ctx.hosting.keeps_save_of = lambda world_id, kept=kept: kept
            before = len(self.calls("request_world"))
            card.start(world)
            self.settle(self.model)
            self.assertEqual(len(self.calls("request_world")), before + 1, world["status"])

    def crew(self, card):
        """A crew that can bring a save in; returns the worlds it was asked to start here."""
        sent = []
        card.ctx.crew = crew = MagicMock(available=True, can_pull=True, starting=None, pulling=None)
        crew.engine.expected_save.return_value = None
        crew.copy_for.return_value = None
        crew.start_here.side_effect = lambda world_id, done, *more, **how: sent.append(world_id) or True
        self.fake.answers["worlds/snapshots"] = {"snapshots": []}
        return sent

    def test_a_host_that_changed_meanwhile_is_taken_over(self):
        """The list still named this PC; sharever.app knows another one hosted the world since."""
        view, card = self.card({**FRESH, "status": "stopped", "hostDeviceId": "me", "hostIsThisDevice": True})
        sent = self.crew(card)
        self.fake.fail["request_world"] = SocialError("forbidden", 403)
        card.start(card.worlds[0])
        self.settle(self.model)
        self.assertEqual((len(self.calls("request_world")), sent), (1, [WORLD]))

    def test_a_refusal_says_why(self):
        view, card = self.card(FRESH)
        self.fake.claim_error = SocialError("forbidden", 403)
        card.start(FRESH)
        self.settle(self.model)
        # One card says why (0.4.8: no toast besides it).
        self.assertEqual(card.start_failure["name"], "Web Island")
        self.assertIn("This PC can’t host this world", card.start_failure["reason"])

    def test_a_pc_that_cant_host_says_so_and_asks_nothing(self):
        view, card = self.card(FRESH)
        self.screens.prep.busy = True
        card.start(FRESH)
        self.settle(self.model)
        self.assertEqual(self.calls("claim_host"), [])
        self.assertEqual(self.toasts[-1][0], "Web Island can’t start on this PC yet")
        self.assertIn("Wait until the ARK server files", self.toasts[-1][1])

    def test_a_conflict_says_busy_or_running_elsewhere(self):
        view, card = self.card(FRESH)
        for reason, words in (("busy", "You can join as soon as it’s running"), ("active", "Join it instead"),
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
        self.assertIn("only on the PC that hosted last", card.blocked["text"])
        self.assertIn("Nothing was lost", card.blocked["text"])
        self.assertTrue(card.blocked["title"].startswith("Waiting for the newest save"))
        world_id = FRESH["worldId"].lower()
        self.assertIn(world_id, card.awaiting)
        action = card.play_button(FRESH)
        self.assertEqual(action.text(), "Start")
        self.assertTrue(action.isEnabled())
        self.assertIn("Try again", card.blocked["text"])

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
        card.start = lambda world, continue_from_last=False, by_itself=False: started.append((world, by_itself))
        card.site = {world_id: FRESH}
        card.ctx.crew = SimpleNamespace(known={world_id: {"latest": {"sha256": "ab" * 32}}},
                                        has_save=lambda wid, sha: sha == "ab" * 32)
        card.check_awaiting()
        self.assertEqual(card.awaiting, {})
        self.assertIsNone(card.blocked)
        self.assertEqual(started, [(FRESH, True)])   # here, whoever hosted it last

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
                                "role": "admin", "crewName": "Crew"})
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

    def nowhere(self, role="owner", rows=None):
        """A world whose newest save no PC has any more, started on a PC that has no save of it either."""
        world = {**FRESH, "status": "stopped", "hostDeviceId": "me", "hostIsThisDevice": True, "role": role}
        view, card = self.card(world)
        card.ctx.hosting.keeps_save_of = lambda world_id: False
        sent = self.crew(card)
        card.ctx.crew.lost.side_effect = lambda world_id, latest: latest.get("held") is False
        card.ctx.crew.older_copy.return_value = None
        self.fake.answers["worlds/snapshots"] = {"latestSaveHeld": False, "snapshots": rows or [
            {"sha256": "b" * 64, "sizeBytes": 5, "hostEpoch": 3, "role": "source", "available": False,
             "createdAt": "2026-12-24T20:00:00Z"}]}
        return world, card, sent

    def test_a_world_whose_saves_are_on_no_pc_can_begin_again_when_its_owner_says_so(self):
        """25 Dec review: its only save was deleted for good; Start said "isn't available" for ever, with no way on."""
        world, card, sent = self.nowhere()
        with patch("sharever_connect.views.web_worlds.confirm", return_value=False) as asked:
            card.start(world)
            self.settle(self.model)
        self.assertEqual(asked.call_args.args[1:4], ("Start Web Island as a new world?", web_worlds.NEW_WORLD_LINE,
                                                     "Start new world"))
        self.assertTrue(asked.call_args.kwargs["destructive"], "Cancel is the default answer")
        self.assertEqual((sent, self.calls("claim_host"), self.calls("request_world")), ([], [], []))
        self.assertIn("Nothing was started.", card.blocked["text"])
        with patch("sharever_connect.views.web_worlds.confirm", return_value=True):
            card.start(world)
            self.settle(self.model)
        self.assertEqual(sent, [WORLD])
        how = card.ctx.crew.start_here.call_args.kwargs
        self.assertEqual((how["continue_from_last"], how["latest"]), (True, None))   # sharever.app decides at the claim

    def test_nobody_else_is_asked_and_never_while_a_pc_still_has_a_save(self):
        world, card, sent = self.nowhere(role="member")
        with patch("sharever_connect.views.web_worlds.confirm", return_value=True) as asked:
            card.start(world)
            self.settle(self.model)
        asked.assert_not_called()
        self.assertTrue(card.blocked["text"].endswith(web_worlds.ASK_NEW))
        older = {"sha256": "a" * 64, "sizeBytes": 5, "hostEpoch": 2, "role": "replica", "available": True,
                 "createdAt": "2026-12-23T20:00:00Z"}
        newest = {"sha256": "b" * 64, "sizeBytes": 5, "hostEpoch": 3, "role": "source", "available": False,
                  "createdAt": "2026-12-24T20:00:00Z"}
        for rows in ([newest, older], [{**newest, "available": True}]):   # a PC that is only off still has its save
            world, card, sent = self.nowhere(rows=rows)
            with patch("sharever_connect.views.web_worlds.confirm", return_value=True) as asked:
                card.start(world)
                self.settle(self.model)
            asked.assert_not_called()
            self.assertEqual(sent, [])
            self.assertNotIn("Nothing was started.", card.blocked["text"])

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
        join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island" and b.property("cardHidden")]
        self.assertFalse(join.isEnabled())
        self.assertEqual(join.toolTip(), OFFLINE_JOIN)

    def test_offline_shows_the_way_online_and_never_ready(self):
        from sharever_connect.views.state import OFFLINE_HOST
        view, card = self.card({**FRESH, "status": "stopped", "hostDeviceId": "me", "hostIsThisDevice": True})
        holder = view.rows_by_key()[("web", WORLD)]
        self.assertEqual((holder.action.text(), holder.tag.text.text()), ("Start", "Ready"))
        self.model.session.appear_offline = True
        view.refresh()   # by itself: what the rows are made from says it changed
        self.drain()
        holder = view.rows_by_key()[("web", WORLD)]
        self.assertEqual((holder.action.text(), holder.tag.text.text()), ("Go online", "Not running"))
        heading = web_worlds.offline_header(SimpleNamespace(state="attention"), holder.action)
        self.assertEqual(heading.state, "attention", "a problem keeps its own words")
        asked = []
        view.ctx.window = SimpleNamespace(change_appear_offline=asked.append)
        holder.action.click()
        self.assertEqual(asked, [False])
        self.assertEqual(self.calls("claim_host"), [])
        card.start(card.worlds[0])   # asked for from elsewhere: refused, with the way out on the toast
        self.assertEqual(self.toasts[-1][1], OFFLINE_HOST)
        self.assertEqual(self.toasts[-1][3][0], "Go online")

    def test_home_says_that_the_player_appears_offline(self):
        from sharever_connect.views.common import HOME
        window = self.parity_window()
        home = window.views[HOME]
        for tile in (home.account, home.game, home.files):
            tile.set("Fine", "", "success")
        self.model.session.appear_offline = True
        home.connection.refresh()
        self.assertEqual(home.connection.text.text(), "Connected · You’re offline to friends")
        home.connection.build()
        self.assertFalse(home.connection.online.isHidden())
        self.assertTrue(home.summary.isHidden())
        self.model.session.appear_offline = False
        home.connection.refresh()
        self.assertEqual(home.connection.text.text(), "Connected · This PC is ready")
        self.assertTrue(home.connection.online.isHidden())
        self.assertFalse(home.summary.isHidden())

    def test_card_overview_and_saves_tab_agree_on_where_the_save_is(self):
        """A world this PC hosts, as sharever.app says, but that isn't kept here (removed from this PC): its card said
        "Latest save is on this PC", its Overview "With the host" and its Saves tab "No save on this PC yet"."""
        from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
        from sharever_connect.views.world_page import WorldPage
        for status, words in (("stopped", "No save on this PC yet"), ("not_started", "No save yet")):
            view, card = self.card({**FRESH, "status": status, "hostDeviceId": "me", "hostIsThisDevice": True})
            box = QWidget()
            self.addCleanup(box.deleteLater)
            view.web_details(card.worlds[0], QVBoxLayout(box))
            self.assertIn(words, view.rows_by_key()[("web", WORLD)].line.facts.said())
            tile, = [part.text() for part in box.findChildren(QLabel) if part.property("quickFact") == "Saves"]
            page = SimpleNamespace(source=lambda: ("web", card.worlds[0]))
            self.assertEqual((tile, WorldPage.no_saves(page)), (words, words))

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
        join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island" and b.property("cardHidden")]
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
                join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island" and b.property("cardHidden")]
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
                join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island" and b.property("cardHidden")]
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
                join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island" and b.property("cardHidden")]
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
        self.assertEqual(web_worlds.start_plan(None, {**world, "hostOnline": True})[0], "here")

    def test_a_viewer_is_never_offered_start_here(self):
        viewer = {**FRESH, "status": "host_offline", "hostDeviceId": "pc-2", "role": "viewer"}
        self.assertEqual(web_worlds.start_plan(None, viewer), ("ask", web_worlds.ASK_HOST))

    def test_an_invited_player_is_never_offered_start_here(self):
        """Their friend's PC is off: the page said "Only the owner’s PCs can start this world" beside a Start."""
        from sharever_connect import world_state
        for row in ({"status": "host_offline"}, {"status": "stopped", "hostOnline": False}, {"status": "stopped"},
                    {"status": "not_started", "hostDeviceId": None}):
            friend = {**FRESH, "hostDeviceId": "pc-2", "role": "player", "crewName": None, **row}
            self.assertEqual(web_worlds.start_plan(None, friend), ("ask", web_worlds.ASK_FRIEND))
            self.assertFalse(world_state.facts_from_web(friend).can_start_here)
        view, card = self.card({**FRESH, "hostDeviceId": "pc-2", "role": "player", "status": "host_offline"})
        start, = self.web_starts(view)
        self.assertFalse(start.isEnabled())
        self.assertEqual((start.text(), start.toolTip()), ("Start", web_worlds.ASK_FRIEND))
        crew = {**FRESH, "status": "host_offline", "hostDeviceId": "pc-2", "role": "player", "crewName": "Crew"}
        self.assertTrue(web_worlds.can_host(crew))
        self.assertTrue(world_state.facts_from_web(crew).can_start_here)

    def test_a_viewer_is_told_to_ask(self):
        viewer = {**FRESH, "status": "stopped", "hostDeviceId": "pc-2", "role": "viewer"}
        view, card = self.card(viewer)
        start, = self.web_starts(view)
        self.assertFalse(start.isEnabled())
        self.assertEqual(start.toolTip(), web_worlds.ASK_HOST)
        card.start(viewer)
        self.assertEqual(self.calls("request_world") + self.calls("claim_host"), [])
        self.assertEqual(self.toasts[-1][1], web_worlds.ASK_HOST)

    def test_a_world_on_a_friends_pc_is_stopped_only_there(self):
        """sharever.app takes Stop from the PC that runs it alone, so nothing here offers it."""
        view, card = self.card({**FRESH, "status": "running", "hostDeviceId": "pc-2", "hostName": "Anna"})
        self.assertEqual(self.web_starts(view) + self.buttons(view, "Stop"), [])
        self.assertEqual([a for b in self.buttons(view, "More") for a in b.popup_menu.actions()
                          if a.text().startswith("Stop")], [])
        self.assertFalse(card.can_stop(card.worlds[0]))

    def test_a_cancelled_start_is_ready_again_also_after_connect_was_closed(self):
        """25 Dec, "proba": Start, Cancel, and Home kept "Needs attention" with no Start."""
        from sharever_connect import world_state
        from sharever_connect.command_execution import USER_STOPPED
        row = {**FRESH, "status": "error", "hostDeviceId": "me", "hostIsThisDevice": True, "statusNote": None,
               "lastStartFailure": {"deviceId": "me", "name": "Desk", "step": "world.start", "reason": USER_STOPPED,
                                    "at": "2026-12-25T14:36:00Z"}}
        shown = web_worlds.effective(row, "me")
        self.assertEqual((shown["status"], shown["statusNote"], shown["lastStartFailure"]), ("stopped", None, None))
        self.assertNotEqual(world_state.state_of(world_state.facts_from_web(shown)), world_state.ATTENTION)
        broken = web_worlds.effective({**row, "lastStartFailure": {**row["lastStartFailure"], "reason": "No space"}}, "me")
        self.assertEqual(broken["status"], "stopped")          # Start is back, and the page says why it stopped
        self.assertIn("press Start to try again", broken["statusNote"])
        view, card = self.card(row)
        start, = self.web_starts(view)
        self.assertTrue(start.isEnabled())
        start.click()
        self.settle(self.model)
        self.assertEqual(self.calls("request_world")[0][:2], (WORLD, "start"))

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
        join, = [b for b in self.buttons(view, "Join") if b.accessibleName() == "Join Web Island" and b.property("cardHidden")]
        self.assertTrue(join.isEnabled())
        join.click()
        self.assertEqual([t.world for t in joined], [WORLD])

    def test_starting_and_stopping_worlds_show_no_button(self):
        view, card = self.card({**FRESH, "status": "starting", "hostDeviceId": "pc-2"})
        # The button says what the other PC does, as on that PC, and can't be pressed.
        self.assertEqual(self.buttons(view, "Stop") + self.web_starts(view), [])
        self.assertEqual([b.isEnabled() for b in self.buttons(view, "Starting…")], [False])


WORLD_ID = str(__import__("uuid").UUID(FRESH["worldId"]))


class FoundSaveTests(QtCase):
    """A save found on this PC after Connect was installed again (0.4.8: TEST2)."""

    make = test_social.ScreenTests.make
    buttons = test_social.ScreenTests.buttons
    web_starts = test_social.ScreenTests.web_starts
    drain = test_social.ScreenTests.drain
    parity_window = test_social.ScreenTests.parity_window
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
        self.assertIn("Nothing is deleted", asked.call_args[0][2])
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

    make = test_social.ScreenTests.make
    drain = test_social.ScreenTests.drain
    parity_window = test_social.ScreenTests.parity_window

    def row_fits(self, width, height, pulling=False):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QAbstractButton, QLabel
        stopped = {**FRESH, "name": "Test123", "status": "stopped", "hostDeviceId": "pc-2", "hostName": "Test1",
                   "role": "member", "crewName": "Test123"}
        window = self.parity_window()
        crew = MagicMock(available=True, can_pull=True, starting=None, pulling=None)
        if pulling:   # Start while the newest save comes over: its progress shows on the button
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
        wanted = "Getting save… 45%" if pulling else "Start"
        # build13: the card shows no button; its main action (the page's big button) is still there.
        start = [b for b in view.findChildren(QAbstractButton) if b.property("cardHidden") and b.text() == wanted
                 and "Test123" in b.accessibleName()]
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
        from PySide6.QtGui import QFontMetrics
        from PySide6.QtWidgets import QAbstractButton
        from sharever_connect.components import LinkLine
        from sharever_connect.views.card_facts import GLYPH, BandFact
        self.assertEqual([link for link in view.findChildren(LinkLine) if link.isVisible()], [])
        lines = [line for line in view.findChildren(BandFact) if line.isVisible()
                 and line.words.startswith("Saved on Test1’s PC")]
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertNotIn("›", line.words)
        self.assertTrue(line.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertLessEqual(line.mapTo(window, QPoint(line.width(), 0)).x(), window.width())
        words, needs = line.fitting(line.width())
        self.assertIn(words, line.ways)
        self.assertLessEqual(8 + GLYPH + 6 + QFontMetrics(line.type()).horizontalAdvance(words) + 10, needs,
                             f"the save line is squeezed at {width}px ({line.width()}px)")
        self.assertFalse(any(b.text() == "Handover" for b in view.findChildren(QAbstractButton)),
                         "no separate Handover button")

    def controls_centred_and_apart(self, start, width):
        """A world card (0.5.6): one button at its foot, the whole card opens the world's page; its words show whole
        and the state tag sits by the name."""
        from PySide6.QtWidgets import QAbstractButton
        from sharever_connect.components import Pill
        line = start.parentWidget()
        controls = [w for w in line.findChildren(QAbstractButton) if w.isVisible() and w.parentWidget() is line]
        self.assertLessEqual(len(controls), 1, f"one button at most on the card at {width}px")
        for button in controls:
            self.assertGreaterEqual(button.x(), 0)
            self.assertLessEqual(button.x() + button.width(), line.width(), "the button stays inside its card")
        facts = line.facts.geometry()
        self.assertTrue(line.rect().contains(facts), f"the facts run past the card at {width}px")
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
        self.assertEqual(len(words.lines), 2, "the last words and their “?” go to the next line together")
        self.assertEqual(words.lines[-1].replace("\xa0", " "), "crew yet", "no word stands alone on a line")
