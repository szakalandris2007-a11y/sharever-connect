"""Mods 0.5.0 foundation (M1): the device-route client against a local fake of sharever.app, this install's id
in pair/start, and the presence modes. Nothing here reaches the network."""
import re
import tempfile
import unittest
from pathlib import Path

from sharever_connect import install_id, mods_api
from sharever_connect.mods_api import ModEntry, ModsApi, ModsError, Settings
from tests.fake_mods_server import LIMITS, FakeModsServer

S_PLUS = ModEntry("731604991", "Structures Plus (S+)")
PRIMAL = ModEntry("839162288", "Primal Fear")
ETERNAL = ModEntry("893735676", "ARK Eternal")
WORLD = "0b6a9a1e-3c3f-4a55-9d3e-7d3c1b2a4f10"


class Client(unittest.TestCase):
    def setUp(self):
        self.server = FakeModsServer(friends={"friend"})
        self.api = ModsApi(self.server.post)


class TransportTests(unittest.TestCase):
    def test_anything_the_transport_throws_reaches_the_page_as_a_mods_error(self):
        import http.client
        for thrown in (http.client.IncompleteRead(b"{"), RuntimeError("x"), KeyError("y")):
            def post(path, body, limit, thrown=thrown):
                raise thrown
            with self.subTest(thrown=type(thrown).__name__), self.assertRaises(ModsError) as caught:
                ModsApi(post).lists("mine")
            self.assertEqual(caught.exception.code, "network")


class OddAnswerTests(unittest.TestCase):
    def test_an_answer_of_an_odd_shape_is_a_bad_answer_never_a_crash(self):
        """A field of the wrong type (``"core": 5``) used to raise TypeError past every page's ModsError catch,
        leaving its spinner turning."""
        conversation = mods_api.Conversation()
        odd = [("build", {"reply": "x", "pack": {"name": "P", "core": 5}},
                lambda api: api.build(conversation, "a pack", brief={})),
               ("build", {"reply": "x", "pack": {"name": "P", "core": [], "optional": 7}},
                lambda api: api.build(conversation, "a pack", brief={})),
               ("lists", {"lists": [5, "x", None]}, lambda api: api.lists("mine")),
               ("doctor", {"findings": 5, "mods": 3}, lambda api: api.doctor([S_PLUS], ai=False)),
               ("research", {"claims": 5}, lambda api: api.research([S_PLUS.id])),
               ("limits", {"limits": 5}, lambda api: api.limits())]
        for name, doc, call in odd:
            with self.subTest(name=name, doc=doc):
                try:
                    call(ModsApi(lambda path, body, limit, doc=doc: doc))
                except ModsError as error:
                    self.assertEqual(error.code, "bad_answer")


class SaveLimitTests(Client):
    def test_the_save_limit_counts_utf8_bytes_as_sent(self):
        """The body goes out as UTF-8 (social.mods_post): é is two bytes, not the six of a \\u escape, so a
        profile in another alphabet isn't refused long before the server would."""
        accents = "[ServerSettings]\nMessageOfTheDay=" + "é" * 100_000   # a valid line: the INI check passes
        made = self.api.save(name="Accents", kind="settings", settings=Settings(ini=accents))
        self.assertEqual(made.name, "Accents")
        calls = len(self.server.calls)
        with self.assertRaises(ModsError) as caught:
            self.api.save(name="Big", kind="settings", description="é" * 230_000,
                          settings=Settings(ini=accents))
        self.assertEqual(caught.exception.code, "payload_too_large")
        self.assertEqual(len(self.server.calls), calls, "refused here, never sent")


class ListTests(Client):
    def test_save_creates_then_updates_with_the_revision(self):
        made = self.api.save(name="  Starter  ", mods=[S_PLUS])
        self.assertEqual((made.name, made.revision, made.mine, made.mods), ("Starter", 1, True, (S_PLUS,)))
        again = self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1)
        self.assertEqual(again.revision, 2)
        self.assertEqual([entry.id for entry in again.mods], [S_PLUS.id, PRIMAL.id])

    def test_a_stale_revision_is_a_conflict_that_names_the_current_one(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        self.api.save(name="Starter", mods=[PRIMAL], list_id=made.id, expected_revision=1)
        with self.assertRaises(ModsError) as caught:
            self.api.save(name="Mine", mods=[S_PLUS], list_id=made.id, expected_revision=1)
        self.assertEqual((caught.exception.code, caught.exception.status, caught.exception.revision), ("conflict", 409, 2))

    def test_an_update_without_its_revision_never_leaves_the_pc(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        calls = len(self.server.calls)
        with self.assertRaises(ModsError) as caught:
            self.api.save(name="Starter", mods=[S_PLUS], list_id=made.id)
        self.assertEqual(caught.exception.code, "invalid_request")
        self.assertEqual(len(self.server.calls), calls)

    def test_requests_are_checked_before_sending(self):
        bad = [
            ("modlists/save", {"name": "x", "gameId": "ark_se", "mods": [{"id": "12", "label": "", "enabled": True}]}),
            ("modlists/save", {"name": " ", "gameId": "ark_se"}),
            ("modlists/save", {"name": "x", "gameId": "ark_se", "visibility": "public"}),   # only through publish
            ("modlists/save", {"name": "x", "gameId": "ark_se", "tags": ["casual"]}),
            ("modlists/get", {"id": WORLD, "shareCode": "ABCDEFGHJK"}),
            ("modlists/get", {}),
            ("modlists/follow", {"shareCode": "abcdefghjk"}),
            ("mods/doctor", {"gameId": "ark_se", "mods": []}),
            ("mods/research", {"gameId": "ark_se", "modIds": ["731604991", "731604991"]}),
            ("worlds/modlist", {"worldId": WORLD}),
            ("modlists/list", {"scope": "everyone"}),
        ]
        for path, body in bad:
            self.assertFalse(mods_api.valid_request(path, body), (path, body))
        self.assertTrue(mods_api.valid_request("modlists/list", {"scope": "mine", "gameId": "ark_se", "page": 1}))
        self.assertEqual(set(mods_api.REQUESTS), set(mods_api.ROUTES) | set(mods_api.ADMIN_ROUTES)
                         | {mods_api.LIMITS_ROUTE})

    def test_history_asks_for_one_list_and_at_most_20_revisions(self):
        check = mods_api.valid_request
        self.assertTrue(check("modlists/history", {"id": WORLD}))
        for limit in (1, 10, 20):
            self.assertTrue(check("modlists/history", {"id": WORLD, "limit": limit}), limit)
        for body in ({}, {"id": WORLD, "limit": 0}, {"id": WORLD, "limit": 21}, {"id": WORLD, "limit": "5"},
                     {"id": WORLD, "limit": 2.5}, {"id": "not-an-id"}, {"id": WORLD, "revision": 2}):
            self.assertFalse(check("modlists/history", body), body)
        self.assertIn("modlists/history", mods_api.ROUTES)

    def test_history_reads_its_answer_tolerantly(self):
        read = mods_api.RevisionHistory.read
        found = read({"latestRevision": 3, "revisions": [
            {"revision": 3, "savedAt": "2026-12-21T14:02:00Z", "savedBy": "Bence", "added": 2, "removed": 0,
             "moved": 1, "toggled": 0, "settingsChanged": True},
            {"revision": 2, "savedAt": None, "savedBy": None, "added": 1, "removed": 1, "moved": None,
             "toggled": None, "settingsChanged": None},
            {"revision": 0}, {"revision": 9, "added": 1}, "odd",
            {"revision": 1, "added": -1, "removed": "2", "moved": 1.5, "toggled": True, "settingsChanged": "yes",
             "savedBy": 7}]})
        self.assertEqual(found.latest_revision, 3)
        self.assertEqual([entry.revision for entry in found.revisions], [3, 2, 1], "newest first, odd ones left out")
        newest, second, first = found.revisions
        self.assertEqual((newest.saved_by, newest.added, newest.moved, newest.settings_changed), ("Bence", 2, 1, True))
        self.assertEqual((second.saved_at, second.saved_by, second.moved, second.toggled, second.settings_changed),
                         (None, None, None, None, None))
        self.assertEqual((first.added, first.removed, first.moved, first.toggled, first.settings_changed,
                          first.saved_by), (None, None, None, None, None, None))
        for odd in (None, [], {"revisions": []}, {"latestRevision": 0, "revisions": []},
                    {"latestRevision": 2, "revisions": {}}):
            self.assertIsNone(read(odd), odd)

    def test_history_through_the_fake_server_and_its_old_self(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        self.api.save(name="Starter", mods=[PRIMAL, S_PLUS], list_id=made.id, expected_revision=1)
        with self.assertRaises(ModsError) as caught:
            self.api.history(made.id)   # the old server: no route
        self.assertEqual((caught.exception.code, caught.exception.status), ("not_found", 404))
        self.server.history_live = True
        found = self.api.history(made.id, limit=5)
        self.assertEqual(self.server.calls[-1], ("modlists/history", {"id": made.id, "limit": 5}))
        self.assertEqual([(entry.revision, entry.added, entry.removed, entry.moved) for entry in found.revisions],
                         [(2, 1, 0, 0), (1, 1, 0, 0)])
        self.assertEqual(found.revisions[0].saved_by, "Me")
        self.api.history(made.id, limit=99)
        self.assertEqual(self.server.calls[-1][1]["limit"], 20, "never more than the server takes")
        self.server.user = "stranger"
        with self.assertRaises(ModsError) as caught:
            self.api.history(made.id)   # a list this account can't read
        self.assertEqual(caught.exception.code, "not_found")

    def test_tags_are_only_the_ones_every_server_layer_accepts(self):
        from tests.fake_mods_server import DB_TAGS
        self.assertTrue(set(mods_api.TAGS) <= set(DB_TAGS))
        self.assertEqual(mods_api.ALL_TAGS, DB_TAGS)            # the server's one list, same order
        self.assertTrue(set(mods_api.SHARED_TAGS) <= set(mods_api.ALL_TAGS))
        self.assertEqual(mods_api.TAGS, mods_api.SHARED_TAGS)    # until sharever.app confirms the fix is live
        made = self.api.save(name="Tagged", mods=[S_PLUS], tags=["pve", "qol", "pve"])
        self.assertEqual(made.tags, ("pve", "qol"))

    def test_mods_lists_need_a_mod_and_profiles_need_settings(self):
        with self.assertRaises(ModsError) as caught:
            self.api.save(name="Empty", mods=[])
        self.assertEqual((caught.exception.code, caught.exception.field), ("invalid_request", "mods"))
        profile = self.api.save(name="Boosted", kind="settings", settings=Settings(ini="[ServerSettings]\nXP=2\n"))
        self.assertEqual(profile.settings.ini, "[ServerSettings]\nXP=2\n")

    def test_share_code_follow_and_changed_until_seen(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        code, visibility = self.api.share(made.id)
        self.assertRegex(code, r"^[A-HJ-NP-Z2-9]{10}$")
        self.assertEqual(visibility, "link")
        self.server.lists[made.id]["owner"] = "friend"   # as if a friend made it
        self.server.names["friend"] = "Friend"
        typed = code[:5].lower() + "-" + code[5:]
        self.assertEqual(mods_api.normalize_code(typed), code)
        self.assertEqual(self.api.follow(share_code=typed), made.id)
        followed = self.api.lists("following").lists
        self.assertEqual([(item.id, item.changed, item.share_code) for item in followed], [(made.id, False, None)])
        item = self.server.lists[made.id]
        item["revision"] += 1
        item["history"][item["revision"]] = {"description": "", "mods": [S_PLUS.to_json()], "settings": None}
        self.assertTrue(self.api.lists("following").lists[0].changed)
        self.api.seen(made.id, item["revision"])
        self.assertFalse(self.api.lists("following").lists[0].changed)
        self.assertEqual(self.api.lists("following").lists[0].seen_revision, item["revision"])

    def test_seen_revision_is_read_leniently(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        self.assertIsNone(self.api.lists("mine").lists[0].seen_revision)   # not followed
        doc = self.server.summary(self.server.lists[made.id])
        for value in ("2", 0, -1, True, None):
            self.assertIsNone(mods_api.ListSummary.read({**doc, "seenRevision": value}).seen_revision, value)
        self.assertEqual(mods_api.ListSummary.read({**doc, "seenRevision": 3}).seen_revision, 3)
        self.assertEqual(mods_api.ModList.read({**doc, "seenRevision": 3, "mods": []}).seen_revision, 3)

    def test_older_revisions_can_be_read_for_pinned_worlds(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1)
        old = self.api.revision(made.id, 1)
        self.assertEqual((old.revision, [entry.id for entry in old.mods]), (1, [S_PLUS.id]))

    def test_publish_names_mods_steam_could_not_confirm(self):
        made = self.api.save(name="Mixed", mods=[S_PLUS, ModEntry("2222222222", "Gone")])
        with self.assertRaises(ModsError) as caught:
            self.api.publish(made.id)
        error = caught.exception
        self.assertEqual((error.code, error.reason, error.field, error.mod_ids), ("invalid_request", "not_verified", "mods",
                                                                                  ("2222222222",)))
        clean = self.api.save(name="Clean", mods=[S_PLUS])
        self.assertEqual(self.api.publish(clean.id).visibility, "public")
        self.assertEqual([item.id for item in self.api.lists("community").lists], [clean.id])

    def test_publish_limit_answers_with_when_to_try_again(self):
        for number in range(3):
            self.api.publish(self.api.save(name=f"L{number}", mods=[S_PLUS]).id)
        with self.assertRaises(ModsError) as caught:
            self.api.publish(self.api.save(name="L4", mods=[S_PLUS]).id)
        self.assertEqual((caught.exception.code, caught.exception.status, caught.exception.retry_after,
                          caught.exception.limit), ("daily_limit", 429, 3600, 3))

    def test_one_unreadable_list_is_dropped_not_the_page(self):
        self.api.save(name="Good", mods=[S_PLUS])
        api = ModsApi(lambda path, body, limit: {"lists": [
            {"id": "not-a-uuid", "kind": "mods", "name": "x", "revision": 1, "visibility": "private"},
            {"id": WORLD, "kind": "mods", "name": "Fine\u202e", "revision": 3, "visibility": "public",
             "tags": ["pve", "admin"], "modCount": 2, "followers": 4, "mine": False},
            "junk"], "nextPage": None})
        page = api.lists("community")
        self.assertEqual([(item.id, item.name, item.tags, item.followers) for item in page.lists],
                         [(WORLD, "Fine", ("pve",), 4)])

    def test_errors_carry_only_safe_words(self):
        error = ModsError.from_answer(400, {"error": "invalid_request", "field": "name<script>", "reason": "no_links",
                                            "retryAfterSec": -5, "limit": 3})
        self.assertEqual((error.code, error.field, error.reason, error.retry_after, error.limit),
                         ("invalid_request", None, "no_links", None, 3))
        self.assertEqual(ModsError.from_answer(401, {"error": "whatever"}).code, "unauthorized")
        self.assertEqual(ModsError.from_answer(429, {}).code, "rate_limited")
        self.assertEqual(ModsError.from_answer(500, "<html>").code, "server_error")

    def test_report_and_review(self):
        made = self.api.save(name="Theirs", mods=[S_PLUS])
        self.api.share(made.id)
        self.server.lists[made.id]["owner"] = "friend"
        self.api.report(made.id, "  Spam links  ")
        self.assertEqual(self.server.reports, [(made.id, "Spam links")])
        mine = self.api.save(name="Hidden one", mods=[S_PLUS])
        self.server.lists[mine.id]["hidden"] = {"reason": "reports", "at": "2026-12-21T12:00:00Z", "reviewAsked": False}
        self.assertEqual(self.api.get(mine.id).hidden.reason, "reports")
        self.api.ask_review(mine.id, "It was a mistake")
        with self.assertRaises(ModsError) as caught:
            self.api.ask_review(mine.id, "Again")
        self.assertEqual((caught.exception.code, caught.exception.reason), ("conflict", "already_asked"))


class ModerationTests(Client):
    """Reports and the admin's moderation routes (0078: admin-reported, admin-action, admin-block, admin-ignore)
    against the fake, which follows the migration's rules."""

    def theirs(self, name="Theirs", owner="friend", public=True):
        made = self.api.save(name=name, mods=[S_PLUS])
        self.api.share(made.id)
        item = self.server.lists[made.id]
        item["owner"] = owner
        self.server.names.setdefault(owner, owner.title())
        if public:
            item.update(visibility="public", publishedAt="2026-12-14T10:00:00Z")
        return made

    def report_as(self, user, list_id, reason="Spam or advertising", age=30):
        self.server.user, self.server.names[user] = user, user.title()
        self.server.account_ages[user] = age
        self.server.used["reports"] = 0
        self.api.report(list_id, reason)
        self.server.user = "me"

    def test_a_public_list_hides_itself_after_three_counted_reports(self):
        made = self.theirs()
        self.report_as("kata", made.id)
        self.report_as("kata", made.id)                 # the same account again: nothing more
        self.report_as("young", made.id, age=3)          # kept, but a new account doesn't count
        self.report_as("varga", made.id)
        self.assertIsNone(self.server.lists[made.id].get("hidden"))
        self.report_as("bence", made.id)
        self.assertEqual(self.server.lists[made.id]["hidden"]["reason"], "reports")

    def test_five_reports_a_day_then_rate_limited(self):
        lists = [self.theirs(f"Theirs {n}") for n in range(6)]
        for item in lists[:5]:
            self.api.report(item.id, "Spam")
        with self.assertRaises(ModsError) as caught:
            self.api.report(lists[5].id, "Spam")
        self.assertEqual((caught.exception.code, caught.exception.status, caught.exception.retry_after),
                         ("rate_limited", 429, 86400))

    def test_admin_reported_reads_items_and_only_an_admin_gets_them(self):
        made = self.theirs()
        self.report_as("kata", made.id, "Spam or advertising: links in it")
        self.report_as("young", made.id, age=2)
        with self.assertRaises(ModsError) as caught:
            self.api.admin_reported()
        self.assertEqual(caught.exception.code, "forbidden")
        self.server.admin = True
        page = self.api.admin_reported()
        self.assertEqual(self.server.calls[-1], ("modlists/admin-reported", {"page": 1}))
        case, = page.cases
        self.assertEqual((page.open, page.next_page, case.list.id, case.list.name, case.list.owner), (1, None, made.id,
                                                                                              "Theirs", "Friend"))
        self.assertEqual((case.report_count, case.owner_blocked, case.owner_id, case.waiting), (1, False, None, True))
        self.assertEqual([entry.id for entry in case.list.mods], [S_PLUS.id])
        young, kata = case.reports   # newest first
        self.assertEqual((kata.reason, kata.reporter, kata.counted, kata.ignored),
                         ("Spam or advertising: links in it", "Kata", True, False))
        self.assertEqual(kata.reporter_id, self.server.user_id("kata"))
        self.assertFalse(young.counted)

    def test_hide_keep_hidden_and_restore(self):
        made = self.theirs()
        self.report_as("kata", made.id)
        self.server.admin = True
        with self.assertRaises(ModsError):
            self.api.admin_action(made.id, "hide")   # the server wants a reason for Hide
        self.api.admin_action(made.id, "hide", "spam")
        self.assertEqual(self.server.calls[-1], ("modlists/admin-action", {"id": made.id, "action": "hide",
                                                                          "reason": "spam"}))
        case, = self.api.admin_reported().cases
        self.assertEqual((case.list.hidden.reason, case.reports, case.waiting), ("spam", (), False))
        self.api.admin_action(made.id, "keep_hidden")
        self.api.admin_action(made.id, "restore")
        self.assertEqual(self.api.admin_reported().cases, ())
        for action in ("delete", "block_publishing"):
            with self.assertRaises(ModsError):
                self.api.admin_action(made.id, action)   # not an action: refused before it leaves the PC
        self.assertFalse(mods_api.valid_request("modlists/admin-action", {"id": made.id, "action": "hide",
                                                                          "reason": "x" * 301}))

    def test_block_and_ignore_take_the_account(self):
        made = self.theirs()
        self.report_as("kata", made.id)
        self.server.admin = True
        reporter = self.api.admin_reported().cases[0].reports[0].reporter_id
        self.api.admin_ignore(reporter)
        self.assertEqual(self.server.calls[-1], ("modlists/admin-ignore", {"userId": reporter, "on": True}))
        case, = self.api.admin_reported().cases
        self.assertEqual((case.report_count, case.reports[0].ignored), (0, True))
        owner = self.server.user_id("friend")
        with self.assertRaises(ModsError):
            self.api.admin_block(owner, True)   # blocking needs a reason
        self.api.admin_block(owner, True, "Keeps publishing spam lists")
        self.assertEqual(self.server.calls[-1][1], {"userId": owner, "on": True, "reason": "Keeps publishing spam lists"})
        case, = self.api.admin_reported().cases
        self.assertEqual((case.owner_blocked, case.list.hidden.reason), (True, "blocked"))
        with self.assertRaises(ModsError) as caught:
            self.api.admin_action(made.id, "restore")
        self.assertEqual(caught.exception.reason, "owner_blocked")
        self.api.admin_block(owner, False)
        self.server.send_owner_id = True
        self.assertEqual(self.api.admin_reported().cases[0].owner_id, owner)
        self.server.owner_gone.add(made.id)   # ownerId null: the owner's account is gone
        self.assertIsNone(self.api.admin_reported().cases[0].owner_id)
        self.assertFalse(mods_api.valid_request("modlists/admin-ignore", {"userId": "nope", "on": True}))

    def test_an_unreadable_case_is_dropped(self):
        self.assertIsNone(mods_api.AdminCase.read({"id": "nope"}))
        self.assertIsNone(mods_api.AdminCase.read([]))
        self.assertIsNone(mods_api.Report.read({"reason": "  "}))


class LimitsTests(Client):
    def test_limits_are_read_free_and_a_server_without_them_says_404(self):
        with self.assertRaises(ModsError) as caught:
            self.api.limits()
        self.assertEqual(caught.exception.status, 404)
        self.server.limits_live = True
        self.server.used["doctor"] = 17
        limits = self.api.limits()
        self.assertEqual(self.server.calls[-1], ("mods/limits", {}))
        self.assertTrue(limits.available)
        self.assertEqual(limits.kinds["doctor"], mods_api.Limit(3, 20))
        self.assertEqual((limits.conversations_left, limits.conversations_limit, limits.resets_in), (3, 3, 4 * 3600))
        self.assertIsNone(mods_api.Limits.read({"available": True, "doctor": {"left": 1}}))

    def test_the_allowance_follows_the_limits(self):
        from sharever_connect import mods_ai
        allowance = mods_ai.Allowance()
        limits = mods_api.Limits(True, 3600, {"doctor": mods_api.Limit(4, 20), "deep": mods_api.Limit(0, 3),
                                              "builder": mods_api.Limit(20, 20), "research": mods_api.Limit(6, 6)})
        allowance.apply(limits, 1000.0)
        self.assertEqual(allowance.line("ai", 1000.0), "4 of 20 AI checks left today")
        self.assertEqual(allowance.line("deep", 1000.0), "No deep checks left today · more in about 1 h")
        self.assertTrue(allowance.spent("deep"))
        allowance.apply(mods_api.Limits(False, 3600, limits.kinds), 1000.0)
        self.assertTrue(allowance.spent("ai"))
        self.assertEqual(allowance.line("build", 1000.0), "AI is paused. Everything else works.")


class WorldTests(Client):
    def test_link_a_world_to_a_list_and_unlink(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        link = self.api.link_world(WORLD.upper(), made.id, sync="pinned", revision=1)
        self.assertEqual((link.modlist_id, link.revision, link.sync), (made.id, 1, "pinned"))
        self.assertEqual(self.server.calls[-1][1]["worldId"], WORLD)
        self.assertEqual(self.api.link_world(WORLD, None).modlist_id, None)

    def test_host_mods_reads_what_the_running_host_reported(self):
        self.server.worlds[WORLD] = {"modlistId": None, "host": {
            "status": "running", "current": True, "hostEpoch": 4, "buildId": "1234",
            "mods": [{"id": "731604991", "state": "active", "version": "2026-12-01"}, {"id": "x", "state": "?"}]}}
        host = self.api.host_mods(WORLD)
        self.assertTrue(host.current)
        self.assertEqual([(mod.id, mod.state, mod.version) for mod in host.mods], [("731604991", "active", "2026-12-01")])


class DoctorBuilderResearchTests(Client):
    def test_rules_only_doctor_uses_nothing_from_today(self):
        result = self.api.doctor([PRIMAL, ModEntry("2222222222", "Gone")], ai=False)
        self.assertEqual(result.ai, "skipped")
        self.assertIsNone(result.left)
        self.assertEqual(self.server.used["doctor"], 0)
        titles = sorted(finding.title for finding in result.findings)
        self.assertEqual(titles, ["Needs another mod", "Removed from the Workshop"])
        needs = next(finding for finding in result.findings if finding.title == "Needs another mod")
        self.assertEqual((needs.fix.kind, needs.fix.mod_ids), ("add", (ETERNAL.id,)))
        self.assertIs(self.server.calls[-1][1]["ai"], False)

    def test_ai_may_never_claim_a_verified_issue(self):
        doc = {"checkedAt": "x", "ai": "used", "aiReason": None, "label": "likely_issue", "summary": None, "mods": [],
               "left": 2, "findings": [
                   {"label": "verified_issue", "origin": "ai", "modIds": ["731604991"], "title": "Claimed", "detail": "",
                    "fix": None, "sources": []},
                   {"label": "likely_issue", "origin": "ai", "modIds": ["731604991"], "title": "Maybe", "detail": "",
                    "fix": None, "sources": [{"title": None, "url": "http://insecure", "tier": 3, "quote": "q"},
                                             {"title": "Page", "url": "https://example.org/p", "tier": 2, "quote": "q"}]}]}
        result = ModsApi(lambda path, body, limit: doc).doctor([S_PLUS])
        self.assertEqual([finding.title for finding in result.findings], ["Maybe"])
        self.assertEqual([source.url for source in result.findings[0].sources], ["https://example.org/p"])

    def test_daily_allowance_is_a_429_with_retry_after(self):
        conversation = mods_api.Conversation()
        for _ in range(20):
            self.api.build(conversation, "A relaxed PvE pack", brief={"style": "relaxed"})
        self.assertEqual(len(conversation.history), 12)
        self.assertTrue(re.fullmatch(r"[0-9a-f-]{36}", conversation.id))
        with self.assertRaises(ModsError) as caught:
            self.api.build(conversation, "One more", brief={})
        self.assertEqual((caught.exception.code, caught.exception.retry_after), ("daily_limit", 4 * 3600))

    def test_research_shows_a_claim_only_with_its_source(self):
        doc = {"scope": "mod", "key": "k", "noSources": False, "checkedAt": "x", "cached": True, "left": 3, "claims": [
            {"text": "Works with S+", "sources": []},
            {"text": "Needs ARK Eternal", "sources": [{"title": "Workshop", "url": "https://steamcommunity.com/x",
                                                       "tier": 1, "quote": "Requires ARK Eternal"}]}]}
        research = ModsApi(lambda path, body, limit: doc).research([PRIMAL.id])
        self.assertEqual([claim.text for claim in research.claims], ["Needs ARK Eternal"])
        empty = self.api.research([PRIMAL.id, S_PLUS.id])
        self.assertTrue(empty.no_sources)


class QuoteAndUrlTests(unittest.TestCase):
    PAGE = "https://ark.wiki.gg/wiki/Mod:Primal_Fear"

    def finding(self, label, quote, origin="ai", detail=""):
        return {"label": label, "origin": origin, "modIds": ["731604991"], "title": "T", "detail": detail,
                "fix": None, "sources": [{"title": "Wiki", "url": self.PAGE, "tier": 3, "quote": quote}]}

    def test_an_ai_claim_without_a_verbatim_quote_is_at_most_a_possible_issue(self):
        for label in ("documented_conflict", "likely_issue"):
            self.assertEqual(mods_api.Finding.read(self.finding(label, "")).label, "possible_issue")
            self.assertEqual(mods_api.Finding.read(self.finding(label, "   ")).label, "possible_issue")
            self.assertEqual(mods_api.Finding.read(self.finding(label, "Breaks S+ pillars")).label, label)
        self.assertEqual(mods_api.Finding.read(self.finding("possible_issue", "")).label, "possible_issue")
        self.assertEqual(mods_api.Finding.read(self.finding("no_known_issues", "")).label, "no_known_issues")
        no_sources = dict(self.finding("likely_issue", ""), sources=[])
        self.assertEqual(mods_api.Finding.read(no_sources).label, "possible_issue")
        rules = dict(self.finding("verified_issue", ""), origin="rules", sources=[])
        self.assertEqual(mods_api.Finding.read(rules).label, "verified_issue", "Steam's data needs no quote")

    def test_only_urls_the_tool_returned_stay_in_a_claim(self):
        found = mods_api.Finding.read(self.finding(
            "likely_issue", "q", detail=f"See {self.PAGE} and https://made-up.example/page for more."))
        self.assertEqual(found.detail, f"See {self.PAGE} and for more.")
        doc = {"scope": "mod", "key": "k", "noSources": False, "checkedAt": "x", "cached": False, "left": 5, "claims": [
            {"text": "Read https://elsewhere.example/x", "sources": [{"title": "W", "url": self.PAGE, "tier": 3,
                                                                      "quote": ""}]},
            {"text": f"Needs ARK Eternal ({self.PAGE})", "sources": [{"title": "W", "url": self.PAGE, "tier": 3,
                                                                      "quote": "Requires ARK Eternal"}]},
            {"text": "https://only-a-link.example", "sources": [{"title": "W", "url": self.PAGE, "tier": 3,
                                                                  "quote": "x"}]}]}
        research = ModsApi(lambda path, body, limit: doc).research(["839162288"])
        self.assertEqual([claim.text for claim in research.claims], ["Read", f"Needs ARK Eternal ({self.PAGE})"])
        self.assertEqual([claim.quoted for claim in research.claims], [False, True])
        pick = mods_api.Pick.read({"id": "731604991", "reason": "Fan site https://x.example says so",
                                   "sources": [{"url": self.PAGE, "tier": 3, "quote": "q"}]})
        self.assertEqual(pick.reason, "Fan site says so")


class ConversationTests(unittest.TestCase):
    def test_one_turn_is_two_history_entries_and_twelve_turns_fill_it(self):
        self.assertEqual(mods_api.REQUESTS["mods/build"]["properties"]["history"]["maxItems"], mods_api.HISTORY_MAX)
        server = FakeModsServer()
        api = ModsApi(server.post)
        conversation = mods_api.Conversation()
        for turn in range(1, 13):
            api.build(conversation, f"Message {turn}", brief={})
            self.assertEqual(conversation.turns, turn)
            self.assertEqual(len(conversation.history), min(12, 2 * turn))
            self.assertEqual(conversation.full, turn == 12)
        self.assertEqual(conversation.history[0], {"role": "user", "text": "Message 7"})

    def test_the_fake_allows_three_conversations_a_day(self):
        server = FakeModsServer()
        api = ModsApi(server.post)
        for _ in range(3):
            api.build(mods_api.Conversation(), "Hi", brief={})
        same = mods_api.Conversation()
        with self.assertRaises(ModsError) as caught:
            api.build(same, "Hi", brief={})
        self.assertEqual((caught.exception.code, caught.exception.field, caught.exception.limit),
                         ("daily_limit", "conversation", 3))
        self.assertIsNone(caught.exception.retry_after, "no retryAfterSec on this one")
        self.assertEqual(server.used["build"], 3, "a refused conversation spends no message")


class MonthlyCapApiTests(unittest.TestCase):
    def test_the_fakes_daily_limits_follow_the_contract(self):
        self.assertEqual({key: LIMITS[key] for key in ("doctor", "deep", "build", "conversations", "research")},
                         {"doctor": 20, "deep": 3, "build": 20, "conversations": 3, "research": 6})

    def test_the_cap_reads_from_every_ai_route(self):
        server = FakeModsServer()
        server.limits_live = server.monthly_cap = True
        api = ModsApi(server.post)
        limits = api.limits()
        self.assertEqual((limits.available, limits.resumes_at), (False, None))
        self.assertIsNone(api.doctor([S_PLUS]).resumes_at, "before the publish: no date")
        server.resumes_at = "2027-01-01T00:00:00Z"
        self.assertEqual(api.limits().resumes_at, "2027-01-01")
        result = api.doctor([S_PLUS])
        self.assertEqual((result.ai, result.ai_reason, result.left, result.resumes_at),
                         ("unavailable", "monthly_limit", None, "2027-01-01"))
        self.assertTrue(result.findings == () or all(f.origin == "rules" for f in result.findings))
        for call in (lambda: api.build(mods_api.Conversation(), "Hi", brief={}),
                     lambda: api.research([S_PLUS.id])):
            with self.assertRaises(ModsError) as caught:
                call()
            error = caught.exception
            self.assertEqual((error.code, error.reason, error.status, error.resumes_at),
                             ("ai_unavailable", "monthly_limit", 503, "2027-01-01"))
            self.assertIsNotNone(error.left)
        self.assertEqual(server.used["build"] + server.used["research"] + server.used["doctor"], 0)

    def test_a_bad_resume_date_is_left_out(self):
        for value in ("soon", "2027-13-40", 5, None, ""):
            self.assertIsNone(ModsError.from_answer(503, {"error": "monthly_limit", "resumesAt": value}).resumes_at)
        self.assertIsNone(mods_api.Limits.read({
            "available": True, "resumesAt": "2027-01-01", **{kind: {"left": 1, "limit": 2} for kind in
                                                             ("doctor", "deep", "builder", "research")}}).resumes_at,
            "a date only while AI is paused")

    def test_the_paused_line(self):
        from sharever_connect import mods_ai
        allowance = mods_ai.Allowance()
        allowance.pause()
        self.assertEqual(allowance.line("ai", 0), "AI is paused. Everything else works.")
        allowance.pause("2027-02-01")
        self.assertEqual(allowance.line("research", 0), "AI is paused until 1 February. Everything else works.")
        self.assertTrue(allowance.spent("build"))
        self.assertTrue(mods_ai.monthly_limit(ModsError.from_answer(503, {"error": "ai_unavailable",
                                                                          "reason": "monthly_limit"})))
        for reason in ("not_configured", "incomplete", "error", None):
            self.assertFalse(mods_ai.monthly_limit(ModsError.from_answer(503, {"error": "ai_unavailable",
                                                                               "reason": reason, "left": 4})))
        self.assertFalse(mods_ai.monthly_limit(ModsError("monthly_limit")), "no such error word")

    def test_mods_limits_always_carries_resumes_at(self):
        server = FakeModsServer()
        server.limits_live = True
        api = ModsApi(server.post)
        self.assertIsNone(server.post("mods/limits", {})["resumesAt"])
        self.assertIsNone(api.limits().resumes_at)
        server.monthly_cap, server.resumes_at = True, "2027-01-01"
        self.assertEqual(server.post("mods/limits", {})["resumesAt"], "2027-01-01")


class BuildSizeTests(unittest.TestCase):
    def test_only_the_last_12_entries_go_and_the_oldest_are_dropped_to_fit(self):
        server = FakeModsServer()
        api = ModsApi(server.post)
        conversation = mods_api.Conversation()
        for turn in range(10):
            conversation.history += [{"role": "user", "text": f"u{turn} " + "x" * 1990},
                                     {"role": "assistant", "text": f"a{turn} " + "y" * 1990}]
        message = "m" * 1000
        api.build(conversation, message, brief={"wants": "w" * 500})
        sent = server.calls[-1][1]
        self.assertEqual(sent["message"], message, "the message is never cut")
        self.assertLess(len(sent["history"]), 12)
        self.assertEqual(sent["history"][-1]["text"][:2], "a9", "the newest kept")
        self.assertLessEqual(mods_api.build_size(sent["history"], sent["message"], sent["brief"]),
                             mods_api.BUILD_BUDGET)
        dropped = len(sent["history"])
        self.assertGreater(mods_api.build_size([conversation.history[-dropped - 1]] + sent["history"],
                                               sent["message"], sent["brief"]), mods_api.BUILD_BUDGET,
                           "only as many dropped as needed")
        short = mods_api.Conversation()
        short.history = [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "ok"}] * 8
        api.build(short, "Next", brief={})
        self.assertEqual(len(server.calls[-1][1]["history"]), 12)

    def test_non_ascii_text_is_measured_on_the_safe_side(self):
        history = [{"role": "user", "text": "ő" * 2000}] * 12
        kept = mods_api.fitting_history(history, "é" * 1000, {})
        size = sum(len(__import__("json").dumps(part, ensure_ascii=False)) for part in (kept, "é" * 1000, {}))
        self.assertLessEqual(size, mods_api.BUILD_BUDGET)

    def test_the_fake_answers_413_on_history_past_the_budget(self):
        server = FakeModsServer()
        body = {"gameId": "ark_se", "conversationId": mods_api.Conversation().id, "brief": {}, "message": "Hi",
                "history": [{"role": "user", "text": "x" * 2000}] * 9}
        with self.assertRaises(ModsError) as caught:
            server.post("mods/build", body)
        self.assertEqual((caught.exception.code, caught.exception.status, caught.exception.field),
                         ("payload_too_large", 413, "history"))
        self.assertEqual(server.used["build"], 0)


class PresenceTests(unittest.TestCase):
    def test_mode_body_and_reading(self):
        self.assertEqual(mods_api.presence_body("invisible"), {"mode": "invisible"})
        with self.assertRaises(ModsError):
            mods_api.presence_body("away")
        self.assertEqual(mods_api.presence_mode({"presenceMode": "invisible", "appearOffline": False}), "invisible")
        self.assertEqual(mods_api.presence_mode({"appearOffline": True, "hostOptOut": False}), "offline")
        self.assertEqual(mods_api.presence_mode({"appearOffline": False}), "online")
        self.assertIsNone(mods_api.presence_mode({}))


class InstallIdTests(unittest.TestCase):
    def test_made_once_kept_and_replaced_when_unreadable(self):
        with tempfile.TemporaryDirectory() as folder:
            first = install_id.load_or_create(Path(folder) / "state")
            self.assertRegex(first, r"^[0-9a-f]{32}$")
            self.assertEqual(install_id.load_or_create(Path(folder) / "state"), first)
            (Path(folder) / "state" / install_id.FILE_NAME).write_text("not an id")
            second = install_id.load_or_create(Path(folder) / "state")
            self.assertRegex(second, r"^[0-9a-f]{32}$")
            self.assertNotEqual(second, first)

    def test_kept_apart_from_the_device_key(self):
        self.assertNotEqual(install_id.FILE_NAME, "device-v2.dpapi")

    def test_pair_start_carries_it_and_the_pinned_schema_accepts_it(self):
        from sharever_connect.device_protocol import encode_request
        from sharever_connect.device_session import DeviceSession
        sent = []

        class Transport:
            def request(self, endpoint, data, token, receive):
                sent.append((endpoint, data))
                return lambda: None

        class Store:
            def load(self):
                return None

        value = install_id.new_install_id()
        session = DeviceSession(Store(), Transport(), lambda *args: None, device_name="PC", install_id=value)
        session.begin_pairing()
        endpoint, body = sent[-1]
        self.assertEqual((endpoint, body["installId"]), ("pair/start", value))
        encode_request("pair/start", body)   # Connect's own request check takes it
        session = DeviceSession(Store(), Transport(), lambda *args: None, device_name="PC", install_id="NOT-HEX")
        session.begin_pairing()
        self.assertNotIn("installId", sent[-1][1])


if __name__ == "__main__":
    unittest.main()
