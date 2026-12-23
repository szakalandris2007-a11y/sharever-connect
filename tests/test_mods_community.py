"""Mods 0.5.0 part C against local fakes only: the Community tab (browse, follow, copy, publish, unpublish,
report, ask for review), the admin's Reported lists, and Invisible as the third presence choice.

The fake below is tests/fake_mods_server.FakeModsServer (reports that hide a list after three, the daily report
limit, the account-age rule, the admin's routes) with several accounts, and a 404 for the admin's moderation
routes (mods_api.ADMIN_ROUTES) until they are live. Nothing here reaches the network."""

import os
import re
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEvent
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QWidget

from sharever_connect import mods_api, mods_moderation, presence
from sharever_connect.components import Dialog, apply_theme
from sharever_connect.mods_api import ModEntry, ModsApi, ModsError
from sharever_connect.views import mods_admin, mods_community, mods_page
from tests.fake_mods_server import LIMITS, FakeModsServer

APP = QApplication.instance() or QApplication([])
S_PLUS = ModEntry("731604991", "Structures Plus (S+)")
PRIMAL = ModEntry("839162288", "Primal Fear")
ETERNAL = ModEntry("893735676", "ARK Eternal")
NOT_ARK = ModEntry("1111111111", "Not an ARK item")


class CommunityFake(FakeModsServer):
    """FakeModsServer with several accounts taking turns: which of them are admins, and whether sharever.app
    answers the admin's moderation routes yet (a 404 until it does). The report rules (hide after
    HIDE_AFTER, the daily limit, the account-age rule) and the admin routes are the shared fake's."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.admins = {"abel"}
        self.moderation_live = True

    def post(self, path, body, limit=1024 * 1024):
        self.admin = self.user in self.admins
        if path in mods_api.ADMIN_ROUTES and not self.moderation_live:
            self.calls.append((path, body))
            raise ModsError.from_answer(404, {"error": "not_found"})
        return super().post(path, body, limit)


def now(owner, key, work, done):
    done(work())


class Features:
    def __init__(self, admin=False):
        self.live, self.admin = True, admin

    def has(self, name):
        return self.live and name == "modlists"


def accept_dialogs(answer=QDialog.DialogCode.Accepted):
    return mock.patch.object(Dialog, "exec", lambda self: answer)


class Base(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)
        for module in (mods_community, mods_admin, mods_page):
            patcher = mock.patch.object(module, "read_later", now)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.server = CommunityFake(user="me", name="Mazsolka")
        self.server.names.update(bence="Bence", lilla="Lilla", kata="kata_92", varga="Varga", abel="Ábel")
        self.features = Features()
        self.toasts = []
        self.ctx = SimpleNamespace(social=SimpleNamespace(features=self.features,
                                                          client=SimpleNamespace(mods_post=self.server.post)),
                                   toast=lambda title, body="", *a, **k: self.toasts.append((title, body)))
        self.api = ModsApi(self.server.post)

    def as_user(self, user):
        self.server.user = user

    def public_list(self, owner, name, mods=(S_PLUS, PRIMAL, ETERNAL), tags=(), kind="mods"):
        """A list ``owner`` made and published (the fake's Steam knows every mod in it)."""
        before = self.server.user
        self.as_user(owner)
        made = self.api.save(name=name, mods=list(mods), tags=list(tags), kind=kind)
        self.api.publish(made.id)
        self.server.used["publish"] = 0
        self.as_user(before)
        return made

    def tearDown(self):
        import gc
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        gc.collect()


class CommunityBase(Base):
    def setUp(self):
        super().setUp()
        self.panel = mods_community.CommunityPanel(self.ctx)
        self.panel.resize(1100, 900)

    def open(self):
        self.panel.model.load()
        return self.panel.cards

    def card(self, name):
        return next(card for card in self.panel.cards if card.item.name == name)


class CommunityTests(CommunityBase):
    def test_public_lists_show_who_made_them_their_followers_mods_and_tags(self):
        self.public_list("bence", "Primal Fear, the full set", tags=("creatures", "building", "hardcore"))
        self.public_list("lilla", "Cozy builders", mods=(S_PLUS,), tags=("building", "pve"))
        self.as_user("bence")
        self.api.save(name="Not shared", mods=[S_PLUS])   # private: never in Community
        self.as_user("me")
        cards = self.open()
        self.assertEqual({card.item.name for card in cards}, {"Primal Fear, the full set", "Cozy builders"})
        card = self.card("Primal Fear, the full set")
        self.assertEqual(card.by.text(), "Mod list by Bence")
        self.assertEqual(card.followers.text(), "0")
        self.assertRegex(card.facts.text(), r"^3 mods · published \d+ Dec$")
        tags = [w.text() for w in card.findChildren(QLabel) if w.property("role") == "chip"]
        self.assertEqual(tags, ["Dinos", "Building", "Hardcore"])
        self.assertEqual(set(card.buttons), {"Follow", "Save a copy", "Report"})
        scopes = [body["scope"] for path, body in self.server.calls if path == "modlists/list"]
        self.assertIn("mine", scopes)   # your own lists, for the strip above

    def test_search_kind_tag_and_sort_go_to_sharever_app(self):
        self.public_list("bence", "Primal pack", tags=("pve",))
        self.open()
        self.panel.search.setText("primal")
        self.panel.search.returnPressed.emit()
        body = [b for p, b in self.server.calls if p == "modlists/list" and b["scope"] == "community"][-1]
        self.assertEqual((body["q"], body["sort"]), ("primal", "followers"))
        self.panel.pick_kind("world")
        self.panel.pick_tag("pve")
        body = [b for p, b in self.server.calls if p == "modlists/list" and b["scope"] == "community"][-1]
        self.assertEqual((body["kind"], body["tag"]), ("world", "pve"))
        self.assertEqual((self.panel.state.title.text(), self.panel.state.detail.text()),
                         mods_community.NOTHING_FOUND[1:])
        self.assertTrue(self.panel.state.isVisibleTo(self.panel))
        self.assertEqual(self.panel.tag_buttons["pve"].property("kind"), "primary")
        self.panel.pick_tag("pve")   # again: no tag
        self.assertEqual(self.panel.tag_buttons["pve"].property("kind"), "secondary")
        self.panel.next_sort()
        body = [b for p, b in self.server.calls if p == "modlists/list" and b["scope"] == "community"][-1]
        self.assertEqual(body["sort"], "newest")
        self.assertEqual(self.panel.sort_button.text(), "Newest")
        self.assertNotIn("tag", body)
        self.assertTrue(all(mods_api.valid_request(p, b) for p, b in self.server.calls))

    def test_only_the_eight_shared_tags_are_offered_until_all_tags_are_live(self):
        self.assertFalse(mods_api.ALL_TAGS_LIVE)
        self.assertEqual(tuple(self.panel.tag_buttons), mods_api.SHARED_TAGS)

    def test_follow_then_following_unfollows_and_the_page_hears_of_it(self):
        made = self.public_list("bence", "Primal pack")
        heard = []
        self.panel.model.others_changed.connect(heard.append)
        self.open()
        card = self.card("Primal pack")
        self.assertEqual([(words, control.property("glyph")) for words, control in card.buttons.items()],
                         [("Follow", "Users"), ("Save a copy", "Copy"), ("Report", "Flag")])   # board M11: a flag
        card.buttons["Follow"].click()
        self.assertIn(("me", made.id), self.server.follows)
        card = self.card("Primal pack")
        self.assertEqual(card.buttons["Following"].property("glyph"), "Users")
        self.assertEqual(card.followers.text(), "1")
        self.assertEqual(heard, [("following",)])
        card.buttons["Following"].click()
        self.assertNotIn(("me", made.id), self.server.follows)
        self.assertIn("Follow", self.card("Primal pack").buttons)
        self.assertNotIn("worlds/modlist", [path for path, _ in self.server.calls])   # never touches a world

    def test_save_a_copy_makes_a_list_of_your_own(self):
        self.public_list("bence", "Primal pack")
        self.open()
        self.card("Primal pack").buttons["Save a copy"].click()
        mine = self.api.lists("mine").lists
        self.assertEqual([item.name for item in mine], ["Primal pack (copy)"])
        self.assertEqual(self.toasts[-1][0], "Copy saved")

    def test_a_report_needs_a_reason_and_keeps_the_reporter_private(self):
        made = self.public_list("varga", "1000x arena", mods=(S_PLUS,), kind="mods")
        self.open()
        dialog = mods_community.ReportDialog(self.panel, self.panel.model, self.card("1000x arena").item,
                                             self.panel.toast)
        self.assertEqual(dialog.heading.text(), "Report “1000x arena”")
        self.assertFalse(dialog.confirm_button.isEnabled())   # no reason chosen for you
        self.assertIn(mods_community.REPORT_PRIVATE, [w.text() for w in dialog.findChildren(QLabel)])
        offensive = next(b for b in dialog.choices.buttons() if b.text() == "Offensive")
        offensive.setChecked(True)
        dialog.words.setText("  the   description ")
        self.assertEqual(dialog.counter.text(), f"{len('  the   description ')} / {mods_community.WORDS_MAX}")
        dialog.confirm_button.click()
        self.assertEqual(self.server.reports, [(made.id, "Offensive: the description")])
        self.assertEqual(self.toasts[-1], (mods_community.REPORTED, "1000x arena"))
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_a_refused_report_says_why_in_the_dialog(self):
        self.public_list("varga", "1000x arena", mods=(S_PLUS,))
        self.open()
        item = self.card("1000x arena").item
        self.server.used["reports"] = LIMITS["reports"]
        dialog = mods_community.ReportDialog(self.panel, self.panel.model, item, self.panel.toast)
        dialog.choices.buttons()[0].setChecked(True)
        dialog.confirm_button.click()
        # 0078 answers 429 rate_limited without a number
        self.assertEqual(dialog.problem.text(), "That’s today’s limit for reports. The next one is free tomorrow.")
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(self.server.reports, [])
        self.server.used["reports"] = 0
        self.server.account_ages["me"] = 2
        dialog.confirm_button.click()   # a new account's report is kept; it just doesn't count toward hiding
        report, = self.server.report_log
        self.assertFalse(report["counted"])

    def test_three_reports_hide_a_list_and_its_owner_can_ask_for_review(self):
        made = self.public_list("me", "Lost Island starter")
        for user in ("kata", "varga", "bence"):
            self.as_user(user)
            self.api.report(made.id, "Misleading name or text")
        self.as_user("me")
        self.open()
        self.assertEqual(self.panel.cards, [])   # out of Community while it is checked
        own, = self.panel.own_cards
        self.assertEqual(own.state.text.text(), "Under review")
        self.assertEqual(own.line.text(), "Out of Community while it is checked. Players reported it. It still works "
                                          "for you, your followers and your worlds.")
        self.assertEqual(self.server.lists[made.id]["hidden"]["reason"], "reports")   # 0078: what the server keeps
        self.assertIn("Ask for review", own.buttons)
        dialog = mods_community.ReviewDialog(self.panel, self.panel.model, own.item, self.panel.toast)
        dialog.note.setPlainText("The name says exactly what is in it.")
        self.assertEqual(dialog.counter.text(), "36 / 300")
        dialog.confirm_button.click()
        self.assertEqual(self.server.review_notes[made.id], "The name says exactly what is in it.")
        own, = self.panel.own_cards
        self.assertRegex(own.line.text(), r"^Review asked \d+ Dec\. A notice arrives when it is decided\.$")
        self.assertEqual(own.buttons, {})
        again = mods_community.ReviewDialog(self.panel, self.panel.model, made, self.panel.toast)
        again.confirm_button.click()   # asked already: said in place
        self.assertEqual(again.problem.text(), "A review is asked already. A notice arrives when it is decided.")

    def test_an_empty_review_note_still_sends_a_note(self):
        made = self.public_list("me", "Starter")
        self.server.lists[made.id]["hidden"] = {"reason": None, "at": "2026-12-21T10:00:00Z", "reviewAsked": False}
        self.open()
        own, = self.panel.own_cards
        self.assertEqual(own.line.text(), "Out of Community while it is checked. It still works for you, your "
                                          "followers and your worlds.")
        mods_community.ReviewDialog(self.panel, self.panel.model, own.item, self.panel.toast).confirm_button.click()
        self.assertEqual(self.server.review_notes[made.id], mods_community.NO_NOTE)

    def test_publish_offers_only_lists_not_in_community_and_names_unverified_mods(self):
        self.public_list("me", "Already out")
        good = self.api.save(name="Island weekend", mods=[S_PLUS, PRIMAL, ETERNAL])
        bad = self.api.save(name="Odd pack", mods=[S_PLUS, NOT_ARK])
        self.open()
        self.assertTrue(self.panel.yours.isVisibleTo(self.panel))
        dialog = mods_community.PublishDialog(self.panel, self.panel.model, self.panel.toast)
        names = sorted(b.text().split("  ·  ")[0] for b in dialog.choices.buttons())
        self.assertEqual(names, ["Island weekend", "Odd pack"])
        self.assertFalse(dialog.confirm_button.isEnabled())
        next(b for b in dialog.choices.buttons() if b.property("listId") == bad.id).setChecked(True)
        dialog.confirm_button.click()
        self.assertEqual(dialog.problem.text(), "Steam couldn’t confirm Not an ARK item. Remove or replace it, "
                                                "then publish.")
        next(b for b in dialog.choices.buttons() if b.property("listId") == good.id).setChecked(True)
        dialog.confirm_button.click()
        self.assertEqual(self.toasts[-1], ("In Community", "Island weekend"))
        self.assertEqual(self.server.lists[good.id]["visibility"], "public")
        self.assertIn("Island weekend", [card.item.name for card in self.panel.cards])
        self.assertTrue(self.card("Island weekend").item.mine)
        self.assertNotIn("Report", self.card("Island weekend").buttons)   # never your own

    def test_quick_actions_on_different_lists_each_run_and_answer(self):
        # Community's actions are keyed by list (and one per list at a time): none replaces another.
        self.public_list("bence", "First")
        self.public_list("lilla", "Second")
        self.open()
        first, second = self.card("First").item, self.card("Second").item
        held = []
        with mock.patch.object(mods_community, "read_later", lambda owner, key, work, done: held.append((work, done))):
            self.assertTrue(self.panel.model.follow(first))
            self.assertTrue(self.panel.model.follow(second))
            self.assertFalse(self.panel.model.unfollow(first), "one action per list at a time")
        self.assertEqual(len(held), 2)
        for work, done in held:
            done(work())
        self.assertTrue(self.card("First").item.following)
        self.assertTrue(self.card("Second").item.following)
        self.assertEqual({key[1] for key in self.server.follows}, {first.id, second.id})

    def test_publish_says_the_daily_limit(self):
        made = self.api.save(name="Island weekend", mods=[S_PLUS])
        self.server.used["publish"] = 3
        self.open()
        dialog = mods_community.PublishDialog(self.panel, self.panel.model, self.panel.toast)
        dialog.choices.buttons()[0].setChecked(True)
        dialog.confirm_button.click()
        self.assertEqual(dialog.problem.text(), "3 publishes a day is the limit. Try again tomorrow.")
        self.assertEqual(self.server.lists[made.id]["visibility"], "private")

    def test_unpublish_asks_then_takes_it_out(self):
        made = self.public_list("me", "Island weekend")
        self.open()
        own, = self.panel.own_cards
        self.assertEqual(own.state.text.text(), "In Community")
        with accept_dialogs(QDialog.DialogCode.Rejected):
            own.buttons["Unpublish"].click()
        self.assertEqual(self.server.lists[made.id]["visibility"], "public")
        with accept_dialogs():
            own.buttons["Unpublish"].click()
        self.assertEqual(self.server.lists[made.id]["visibility"], "link")
        self.assertEqual(self.toasts[-1], ("Out of Community", "Island weekend"))
        self.assertEqual(self.panel.own_cards, [])

    def test_before_the_routes_are_live_nothing_is_asked(self):
        self.features.live = False
        self.panel.model.load()
        self.assertEqual(self.panel.state.detail.text(), mods_community.NOT_YET)
        self.assertEqual(self.panel.state.title.text(), "Not on sharever.app yet")
        self.assertFalse(self.panel.skeleton.isVisibleTo(self.panel))
        self.assertFalse(self.panel.search.isEnabled())
        self.assertEqual(self.server.calls, [])

    def test_offline_and_empty_say_so_calmly(self):
        self.server.offline = True
        self.open()
        self.assertEqual((self.panel.state.title.text(), self.panel.state.detail.text()),
                         ("You are offline", mods_community.ERRORS["network"]))
        self.server.offline = False
        self.panel.state.buttons["Try again"].click()
        self.assertEqual((self.panel.state.title.text(), self.panel.state.detail.text()), mods_community.EMPTY[1:])
        self.assertTrue(self.panel.state.isVisibleTo(self.panel))
        self.assertFalse(self.panel.note.isVisibleTo(self.panel))

    def test_loading_shows_the_pages_skeleton(self):
        self.panel.model.lists = None
        self.panel.model.error = None
        self.panel.render()
        self.assertTrue(self.panel.skeleton.isVisibleTo(self.panel))
        self.assertFalse(self.panel.state.isVisibleTo(self.panel))
        self.open()
        self.assertFalse(self.panel.skeleton.isVisibleTo(self.panel))

    def test_more_pages_add_to_the_cards(self):
        for index in range(26):
            self.public_list(f"user{index}", f"List {index:02d}", mods=(S_PLUS,))
        self.open()
        self.assertEqual(len(self.panel.cards), 24)
        self.assertFalse(self.panel.more.isHidden())
        self.panel.more.click()
        self.assertEqual(len(self.panel.cards), 26)
        self.assertTrue(self.panel.more.isHidden())

    def test_two_columns_on_a_wide_page_one_on_a_narrow_one(self):
        self.public_list("bence", "One")
        self.public_list("lilla", "Two")
        self.open()
        self.panel.resize(1100, 900)
        self.panel.place_cards()
        self.assertEqual(self.panel.columns, 2)
        self.panel.resize(640, 900)
        self.panel.resizeEvent(QResize(self.panel))
        self.assertEqual(self.panel.columns, 1)

    def test_no_words_use_we_or_speak_as_i(self):
        texts = [value for name, value in vars(mods_community).items() if isinstance(value, str) and name.isupper()]
        texts += [value for name, value in vars(mods_admin).items() if isinstance(value, str) and name.isupper()]
        texts += [*presence.DETAILS.values(), *presence.WORDS.values()]
        for text in texts:
            self.assertIsNone(re.search(r"\b(we|our|us|I|me)\b", text), text)


class MineReadTests(CommunityBase):
    def test_your_lists_are_read_again_only_when_stale_or_after_you_publish(self):
        """A filter change used to read your own lists (up to three pages) every time (22 Dec review)."""
        def mine_reads():
            return sum(1 for path, body in self.server.calls if path == "modlists/list" and body["scope"] == "mine")
        self.open()
        self.assertEqual(mine_reads(), 1)
        self.panel.model.set_filter(query="primal")
        self.panel.model.set_filter(kind="settings")
        self.assertEqual(mine_reads(), 1, "a filter change doesn't read your lists again")
        later = time.monotonic() + mods_community.MINE_FRESH_S + 1
        with mock.patch.object(mods_community.time, "monotonic", return_value=later):
            self.panel.model.set_filter(query="")
        self.assertEqual(mine_reads(), 2, "older than a minute: read again")
        made = self.api.save(name="Mine to share", mods=[S_PLUS])
        self.panel.model.publish(made, lambda: None, lambda *_: None)
        self.assertEqual(mine_reads(), 3, "after you publish: read again")



def QResize(widget):
    from PySide6.QtGui import QResizeEvent
    return QResizeEvent(widget.size(), widget.size())


class PageHookTests(Base):
    def test_the_mods_page_community_tab_is_this_panel(self):
        self.public_list("bence", "Primal pack")
        pictures = mock.MagicMock()
        pictures.cached.return_value = None
        with mock.patch("sharever_connect.mod_pictures.shared", return_value=pictures):
            view = mods_page.ModsView(self.ctx)
        view.resize(1180, 820)
        self.assertIsInstance(view.panels["community"], mods_community.CommunityPanel)
        self.assertIs(view.community, view.panels["community"])
        self.assertFalse(view.community.isVisibleTo(view))
        view.show_tab("community")
        self.assertTrue(view.community.isVisibleTo(view))
        view.community.model.load()
        view.community.cards[0].buttons["Follow"].click()
        following = [b for p, b in self.server.calls if p == "modlists/list" and b["scope"] == "following"]
        self.assertTrue(following)   # the page's Following tab reads again


class AdminBase(Base):
    def setUp(self):
        super().setUp()
        self.features.admin = True
        self.server.account_ages.update(kata=34, varga=9, bence=8)
        self.made = self.public_list("lilla", "Lost Island starter")
        self.arena = self.public_list("varga", "1000x arena", mods=(S_PLUS,), kind="mods")
        for user, reason in (("kata", "Misleading name or text: This is not for Lost Island"),
                             ("varga", "Misleading name or text"), ("bence", "Spam or advertising")):
            self.as_user(user)
            self.api.report(self.made.id, reason)
        self.as_user("bence")
        self.api.report(self.arena.id, "Offensive: the description")
        self.as_user("lilla")
        self.api.ask_review(self.made.id, "The name says exactly what is in it.")
        self.as_user("abel")

    def window(self):
        action = mock.MagicMock()
        props = {}
        action.setProperty.side_effect = props.__setitem__
        action.property.side_effect = props.get
        window = SimpleNamespace(ctx=self.ctx, toasts=SimpleNamespace(show=lambda *a, **k: self.toasts.append(a)),
                                 reported_action=action)
        return window, action, props


class AdminTests(AdminBase):
    def test_the_case_page_reads_reports_and_review_notes(self):
        page = self.api.admin_reported()
        self.assertEqual(page.open, 2)
        case = next(case for case in page.cases if case.list.id == self.made.id)
        self.assertEqual(case.list.hidden.reason, "reports")
        self.assertTrue(case.list.hidden.review_asked)
        self.assertEqual(case.review_note, "The name says exactly what is in it.")
        self.assertEqual([(*mods_moderation.split_reason(r.reason), r.reporter, r.counted) for r in case.reports], [
            ("Spam or advertising", "", "Bence", True), ("Misleading name or text", "", "Varga", True),
            ("Misleading name or text", "This is not for Lost Island", "kata_92", True)])   # newest first
        self.assertEqual([entry.id for entry in case.list.mods], [S_PLUS.id, PRIMAL.id, ETERNAL.id])

    def test_requests_are_checked_before_sending(self):
        calls = len(self.server.calls)
        for call in (lambda: self.api.admin_action(self.made.id, "delete"),
                     lambda: self.api.admin_action("nope", "restore"),
                     lambda: self.api.admin_ignore("x"),
                     lambda: self.api.admin_block("x", True, "why"),
                     lambda: self.api.admin_reported(page=99)):
            with self.assertRaises(ModsError):
                call()
        self.assertEqual(len(self.server.calls), calls)

    def test_reason_text_round_trips(self):
        self.assertEqual(mods_moderation.report_reason("spam", " buy   gold "), "Spam or advertising: buy gold")
        self.assertEqual(mods_moderation.report_reason("other"), "Something else")
        self.assertEqual(len(mods_moderation.report_reason("broken", "x" * 500)), 300)
        self.assertEqual(mods_moderation.split_reason("Offensive: rude"), ("Offensive", "rude"))
        self.assertEqual(mods_moderation.split_reason("free words"), ("", "free words"))
        with self.assertRaises(ValueError):
            mods_moderation.report_reason("nope")

    def test_the_menu_row_is_only_for_an_admin_once_the_routes_answer(self):
        window, action, props = self.window()
        self.features.admin = False
        self.assertFalse(mods_admin.update_menu_row(window, action))
        action.setVisible.assert_called_with(False)
        self.features.admin = True
        mods_admin.update_menu_row(window, action)
        action.setVisible.assert_called_with(True)
        self.assertEqual(props["rightText"], "2")
        calls = len(self.server.calls)
        self.assertFalse(mods_admin.update_menu_row(window, action))   # once a minute at most
        self.assertEqual(len(self.server.calls), calls)
        other, other_action, _ = self.window()
        self.server.moderation_live = False
        mods_admin.update_menu_row(other, other_action)
        other_action.setVisible.assert_called_with(False)            # not on sharever.app yet
        self.assertFalse(mods_admin.update_menu_row(other, other_action, force=True))

    def test_reported_lists_restore_keep_hide_block_and_ignore(self):
        dialog = mods_admin.ReportedLists(None, self.api, lambda *a: self.toasts.append(a))
        self.assertEqual(dialog.count.text(), "2 WAITING FOR A DECISION")
        lost = next(card for card in dialog.cards if card.case.list.id == self.made.id)
        self.assertEqual(lost.state.text.text(), "Hidden after reports")
        # admin-reported carries no publish date
        self.assertEqual(lost.line.text(), "Mod list by Lilla · 3 mods · owner asked for review: “The name says "
                                           "exactly what is in it.”")
        # Block publishing needs the owner's account, which this server doesn't send
        self.assertEqual(list(lost.buttons), ["Open the list", "Restore", "Keep hidden"])
        self.assertEqual(lost.rows[2].reason.text(), "Misleading name or text · “This is not for Lost Island”")
        self.assertEqual(lost.rows[2].who.text(), "kata_92")
        arena = next(card for card in dialog.cards if card.case.list.id == self.arena.id)
        self.assertEqual(arena.state.text.text(), "Visible · 1 report")
        self.assertEqual(list(arena.buttons), ["Open the list", "Hide"])
        lost.rows[1].ignore.click()
        self.assertEqual(self.server.calls[-2], ("modlists/admin-ignore", {"userId": self.server.user_id("varga"),
                                                                          "on": True}))
        self.assertIn("varga", self.server.ignored)
        lost = next(card for card in dialog.cards if card.case.list.id == self.made.id)
        self.assertIsNone(lost.rows[1].ignore)
        self.assertEqual(lost.case.report_count, 2)
        lost.buttons["Restore"].click()
        self.assertIsNone(self.server.lists[self.made.id]["hidden"])
        self.assertEqual(self.toasts[-1], ("Back in Community", "Lost Island starter"))
        self.assertEqual(dialog.count.text(), "1 WAITING FOR A DECISION")
        arena, = dialog.cards
        with accept_dialogs():
            arena.buttons["Hide"].click()   # no reason picked: nothing happens
        self.assertIsNone(self.server.lists[self.arena.id].get("hidden"))
        with accept_dialogs(), mock.patch.object(mods_admin.HideDialog, "reason", return_value="rules"):
            arena.buttons["Hide"].click()
        self.assertEqual(self.server.lists[self.arena.id]["hidden"]["reason"], "rules")
        self.assertEqual(dialog.cards, [])   # decided: out of Open
        dialog.show_tab("decided")
        arena, = dialog.cards
        self.assertEqual(arena.state.text.text(), "Hidden · against the rules")
        self.assertEqual(list(arena.buttons), ["Open the list", "Restore"])
        self.assertFalse(dialog.count.isVisibleTo(dialog))
        self.server.send_owner_id = True
        self.server.owner_gone.add(self.arena.id)
        dialog.load()
        arena, = dialog.cards
        self.assertNotIn("Block publishing", arena.buttons, "ownerId null: nobody to block")
        self.server.owner_gone.clear()
        dialog.load()
        arena, = dialog.cards
        self.assertIn("Block publishing", arena.buttons)

        def answer(words, code):
            def exec_(box):
                if isinstance(box, mods_admin.BlockDialog):
                    box.words.setText(words)
                return code
            return mock.patch.object(Dialog, "exec", exec_)

        with answer("Keeps posting spam", QDialog.DialogCode.Rejected):
            arena.buttons["Block publishing"].click()
        self.assertNotIn("varga", self.server.blocked)
        with answer("   ", QDialog.DialogCode.Accepted):
            arena.buttons["Block publishing"].click()   # a reason first
        self.assertNotIn("varga", self.server.blocked)
        with answer("Keeps posting spam", QDialog.DialogCode.Accepted):
            arena.buttons["Block publishing"].click()
        self.assertIn("varga", self.server.blocked)
        arena, = dialog.cards
        self.assertEqual(list(arena.buttons), ["Open the list"])   # no Restore while the owner is blocked

    def test_open_the_list_shows_its_mods(self):
        case = next(case for case in self.api.admin_reported().cases if case.list.id == self.made.id)
        preview = mods_admin.ListPreview(None, case)
        texts = [w.text() for w in preview.findChildren(QLabel)]
        for entry in (S_PLUS, PRIMAL, ETERNAL):
            self.assertIn(entry.label, texts)
            self.assertIn(entry.id, texts)
        pictures = mock.MagicMock()
        pictures.cached.return_value = None
        mods_admin.ListPreview(None, case, pictures)
        (_owner, ids, side, *_rest), _ = pictures.want_ids.call_args
        self.assertEqual((ids, side), ([S_PLUS.id, PRIMAL.id, ETERNAL.id], 28))   # each mod's Workshop picture

    def test_a_player_never_sees_the_cases(self):
        self.as_user("bence")
        with self.assertRaises(ModsError) as caught:
            self.api.admin_reported()
        self.assertEqual(caught.exception.status, 403)
        window, action, _ = self.window()
        mods_admin.update_menu_row(window, action)
        action.setVisible.assert_called_with(False)


# Links, tags and the hidden-list notice (22 Dec) -----------------------------------------------------------------
class LinkRuleTests(unittest.TestCase):
    """sharever.app's link rule (0078 ml_has_url), the same regex on Connect and in the fake server."""

    CAUGHT = ("https://example.com", "http:x", "FTP:files", "www.example.hu", "WWW.Shop", "steam://run/346110",
              "join discord.gg/xyz", "Discord.GG", "example.com", "EXAMPLE.COM", "mail: name@mail.io", "my-site.xyz",
              "xy.co", "ab.info")
    PLAIN = ("example.hu", "shop.de", "Game.ini and GameUserSettings.ini", "Primal Fear v1.5", "Lost Island 2.0",
             "S+ (Structures Plus)", "e.g. dinos first", "Mr. Rex", "a@b.io", "x.com", "")

    def test_both_sides_of_the_rule(self):
        for text in self.CAUGHT:
            self.assertTrue(mods_moderation.has_link(text), text)
        for text in self.PLAIN:
            self.assertFalse(mods_moderation.has_link(text), text)

    def test_connect_and_the_fake_server_use_the_same_rule(self):
        from tests import fake_mods_server
        self.assertEqual(mods_moderation.LINK_RULE, fake_mods_server.LINK.pattern)
        for text in self.CAUGHT + self.PLAIN:
            self.assertEqual(mods_moderation.has_link(text), fake_mods_server.has_url(text, ""), text)

    def test_the_words_name_where_the_link_is(self):
        self.assertEqual(mods_moderation.link_problem("Island", "plain"), "")
        self.assertEqual(mods_moderation.link_problem("xy.com", ""), mods_moderation.LINK_WORDS["name"])
        self.assertEqual(mods_moderation.link_problem("x", "www.y.hu"), mods_moderation.LINK_WORDS["description"])
        self.assertEqual(mods_moderation.link_problem("aa.gg", "bb.io"), mods_moderation.LINK_WORDS["both"])

    def test_plain_text_drops_control_characters(self):
        self.assertEqual(mods_moderation.plain_text("a\tb\x00c\r\n\n\n\nd  e", 600, lines=True), "a b c\n\nd e")
        self.assertEqual(mods_moderation.plain_text("  Ragnarok \n weekend ", 80), "Ragnarok weekend")

    def test_a_private_list_may_hold_links_and_a_public_one_may_not(self):
        server = FakeModsServer()
        api = ModsApi(server.post)
        made = api.save(name="Join discord.gg/xyz", mods=[S_PLUS], description="www.shop.hu")   # private: fine
        made = api.save(name="Island", mods=[S_PLUS], list_id=made.id, expected_revision=made.revision,
                        description="See example.com", visibility="friends")                  # friends: fine
        self.assertEqual(server.lists[made.id]["description"], "See example.com")
        with self.assertRaises(ModsError) as caught:
            api.publish(made.id)
        self.assertEqual((caught.exception.code, caught.exception.field, caught.exception.reason),
                         ("invalid_request", "description", "no_links"))
        api.save(name="Island", mods=[S_PLUS], list_id=made.id, expected_revision=made.revision, description="Plain.")
        api.publish(made.id)
        current = server.lists[made.id]
        self.assertEqual(current["visibility"], "public")
        with self.assertRaises(ModsError) as caught:   # editing a public list: no links, even in the name
            api.save(name="Island example.com", mods=[S_PLUS], list_id=made.id,
                     expected_revision=current["revision"], description="Plain.")
        self.assertEqual((caught.exception.field, caught.exception.reason), ("description", "no_links"))
        self.assertEqual(current["name"], "Island")


class NameDialogLinkTests(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)

    def test_a_new_or_private_list_may_have_a_link_in_its_name(self):
        from sharever_connect.views.mods_dialogs import NameDialog
        for dialog in (NameDialog(None, "New list", "Create"),
                       NameDialog(None, "Rename the list", "Rename", "Island", public=False)):
            dialog.field.setText("Island weekend discord.gg/abc")
            self.assertTrue(dialog.confirm_button.isEnabled())
            self.assertTrue(dialog.problem.isHidden())

    def test_renaming_a_community_list_with_a_link_keeps_the_button_off(self):
        from sharever_connect.views.mods_dialogs import NameDialog
        dialog = NameDialog(None, "Rename the list", "Rename", "Island weekend", public=True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.field.setText("Island weekend discord.gg/abc")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertFalse(dialog.problem.isHidden())
        self.assertEqual(dialog.problem.text(), mods_moderation.LINK_WORDS["name"])
        dialog.field.returnPressed.emit()
        dialog.accept()   # Enter, or the button by any other way: nothing
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
        dialog.field.setText("Island weekend")
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertTrue(dialog.problem.isHidden())

    def test_the_page_passes_whether_the_list_is_in_community(self):
        asked = []
        with mock.patch.object(mods_page.NameDialog, "ask", lambda *a, **k: asked.append(k.get("public"))):
            view = SimpleNamespace(window=lambda: None)
            for visibility in ("public", "friends"):
                mods_page.ModsView.rename(view, SimpleNamespace(name="Island", visibility=visibility))
        self.assertEqual(asked, [True, False])


class PublishFieldsTests(Base):
    def setUp(self):
        super().setUp()
        self.panel = mods_community.CommunityPanel(self.ctx)
        self.made = self.api.save(name="Island weekend", mods=[S_PLUS, PRIMAL, ETERNAL], description="Start here.",
                                  tags=["pve"])
        self.panel.model.load()

    def dialog(self):
        dialog = mods_community.PublishDialog(self.panel, self.panel.model, self.panel.toast)
        next(b for b in dialog.choices.buttons() if b.property("listId") == self.made.id).setChecked(True)
        return dialog

    def sent(self, path):
        return [body for p, body in self.server.calls if p == path]

    def test_the_fields_are_the_lists_own(self):
        dialog = self.dialog()
        self.assertFalse(dialog.details.isHidden())
        self.assertEqual(dialog.name.text(), "Island weekend")
        self.assertEqual(dialog.description.toPlainText(), "Start here.")
        self.assertEqual(dialog.tags.chosen, ["pve"])
        self.assertEqual(dialog.tag_counter.text(), "1 / 5")
        self.assertTrue(dialog.description.isEnabled())
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_a_link_in_the_name_blocks_publish(self):
        dialog = self.dialog()
        dialog.name.setText("Island weekend www.myshop.hu")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.link.text(), mods_moderation.LINK_WORDS["name"])
        self.assertFalse(dialog.link.isHidden())
        before = len(self.server.calls)
        dialog.accept()   # nothing goes out, whatever presses it
        self.assertEqual(self.sent("modlists/publish"), [])
        self.assertEqual(len(self.server.calls), before)
        self.assertEqual(self.server.lists[self.made.id]["visibility"], "private")

    def test_a_link_in_the_description_blocks_publish_until_it_is_gone(self):
        dialog = self.dialog()
        dialog.description.setPlainText("Ask on discord.gg/abc")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.link.text(), mods_moderation.LINK_WORDS["description"])
        dialog.description.setPlainText("Ask in the game chat.")
        self.assertTrue(dialog.link.isHidden())
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_a_list_saved_with_a_link_before_the_rule_opens_blocked(self):
        self.server.lists[self.made.id]["name"] = "Join example.com"
        self.panel.model.load()
        dialog = self.dialog()
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual(self.sent("modlists/publish"), [])
        with self.assertRaises(ModsError) as caught:   # and sharever.app says no as well
            self.api.publish(self.made.id)
        self.assertEqual((caught.exception.field, caught.exception.reason), ("description", "no_links"))
        self.assertEqual(mods_community.publish_error(caught.exception),
                         "sharever.app found a link in the name or description. Take it out, then publish.")

    def test_a_refusal_for_a_link_names_the_field_that_has_it(self):
        # sharever.app says field "description" even when the link is in the name: Connect says where it is
        dialog = self.dialog()
        self.server.lists[self.made.id]["name"] = "Join example.com"   # changed on another PC meanwhile
        dialog.confirm_button.click()
        self.assertIn("modlists/publish", [p for p, _ in self.server.calls])
        self.assertEqual(dialog.problem.text(), mods_moderation.LINK_WORDS["name"])
        self.server.lists[self.made.id].update(name="Island weekend", description="ask on discord.gg/x")
        dialog.confirm_button.click()
        self.assertEqual(dialog.problem.text(), mods_moderation.LINK_WORDS["description"])
        self.assertEqual(self.server.lists[self.made.id]["visibility"], "private")

    def test_name_description_and_tags_are_saved_then_published(self):
        dialog = self.dialog()
        dialog.name.setText("  Island   weekend 2 ")
        dialog.description.setPlainText("Tames fast.\n\n\n\nBuild big.")
        dialog.tags.toggle("building")
        dialog.tags.toggle("creatures")
        dialog.confirm_button.click()
        save, = self.sent("modlists/save")[-1:]
        self.assertEqual((save["id"], save["expectedRevision"]), (self.made.id, 1))
        self.assertEqual(save["name"], "Island weekend 2")
        self.assertEqual(save["description"], "Tames fast.\n\nBuild big.")
        self.assertEqual(save["tags"], ["pve", "building", "creatures"])
        self.assertEqual([entry["id"] for entry in save["mods"]], [S_PLUS.id, PRIMAL.id, ETERNAL.id])   # kept
        paths = [p for p, _ in self.server.calls]
        self.assertLess(len(paths) - 1 - paths[::-1].index("modlists/save"),
                        len(paths) - 1 - paths[::-1].index("modlists/publish"), "saved first, then published")
        stored = self.server.lists[self.made.id]
        self.assertEqual((stored["visibility"], stored["name"], stored["tags"]),
                         ("public", "Island weekend 2", ["pve", "building", "creatures"]))
        self.assertEqual(self.toasts[-1], ("In Community", "Island weekend 2"))
        self.assertTrue(all(mods_api.valid_request(p, b) for p, b in self.server.calls))

    def test_unchanged_fields_publish_without_a_new_revision(self):
        self.dialog().confirm_button.click()
        self.assertEqual(self.server.lists[self.made.id]["visibility"], "public")
        self.assertEqual(self.server.lists[self.made.id]["revision"], 1)   # followers see no new version
        self.assertEqual([b for b in self.sent("modlists/save") if b.get("id")], [])

    def test_the_tags_offered_are_todays_and_a_sixth_cannot_be_picked(self):
        self.assertFalse(mods_api.ALL_TAGS_LIVE)
        dialog = self.dialog()
        self.assertEqual(tuple(dialog.tags.buttons), mods_api.TAGS)
        self.assertEqual(tuple(dialog.tags.buttons), mods_api.SHARED_TAGS)   # what ALL_TAGS_LIVE=False allows
        self.assertFalse(dialog.tags.toggle("overhaul"), "not live yet: not offered")
        for tag in ("pvp", "qol", "building", "maps"):
            self.assertTrue(dialog.tags.toggle(tag))
        self.assertEqual(len(dialog.tags.chosen), 5)
        self.assertEqual(dialog.tag_counter.text(), "5 / 5")
        sixth = dialog.tags.buttons["hardcore"]
        self.assertFalse(sixth.isEnabled())
        sixth.click()
        self.assertFalse(dialog.tags.toggle("hardcore"))
        self.assertNotIn("hardcore", dialog.tags.chosen)
        self.assertTrue(dialog.tags.buttons["pvp"].isEnabled(), "a chosen tag can still be taken away")
        self.assertEqual(dialog.tags.buttons["pvp"].property("kind"), "primary")
        dialog.tags.toggle("pvp")
        self.assertTrue(sixth.isEnabled())
        dialog.tags.toggle("hardcore")
        dialog.confirm_button.click()
        self.assertEqual(self.sent("modlists/save")[-1]["tags"], ["pve", "qol", "building", "maps", "hardcore"])
        with self.assertRaises(ModsError):   # a sixth never leaves Connect
            self.api.save(name="x", mods=[S_PLUS], tags=["pve", "pvp", "qol", "building", "maps", "hardcore"])

    def test_a_list_changed_meanwhile_is_not_saved_over(self):
        dialog = self.dialog()
        self.api.save(name="Island weekend", mods=[S_PLUS], list_id=self.made.id, expected_revision=1,
                      description="Start here.", tags=["pve"])   # another PC saves first
        dialog.description.setPlainText("Mine")
        dialog.confirm_button.click()
        self.assertEqual(dialog.problem.text(), mods_community.CHANGED_MEANWHILE)
        self.assertEqual(self.server.lists[self.made.id]["visibility"], "private")


class NoticeBase(Base):
    def setUp(self):
        super().setUp()
        import tempfile
        from pathlib import Path
        from sharever_connect.local import PreferencesStore
        from sharever_connect.views.ui_state import UiState
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = PreferencesStore(Path(folder.name) / "preferences.json")
        self.notes = []
        self.ctx.ui = UiState(self.store, self.store.load())
        self.ctx.notifier = SimpleNamespace(emit=self.notes.append)
        self.made = self.public_list("me", "Lost Island starter")
        self.panel = mods_community.CommunityPanel(self.ctx)

    def hide(self, reason="reports", asked=False, at="2026-12-22T09:00:00Z"):
        self.server.lists[self.made.id]["hidden"] = {"reason": reason, "at": at, "reviewAsked": asked}


class HiddenNoticeTests(NoticeBase):
    def test_a_list_hidden_after_reports_is_told_once(self):
        self.panel.model.load()
        self.assertEqual(self.notes, [])   # in Community: nothing to say
        for user in ("kata", "varga", "bence"):
            self.as_user(user)
            self.api.report(self.made.id, "Spam or advertising")
        self.as_user("me")
        self.panel.model.load()
        note, = self.notes
        self.assertEqual((note.kind, note.title, note.body, note.tone, note.action),
                         ("mods_review", "Lost Island starter is under review",
                          "It’s hidden from Community until a moderator looks.", "warning", "Ask for review"))
        self.assertEqual(note.page, mods_community.MODS)
        own, = self.panel.own_cards
        self.assertEqual(own.state.text.text(), "Under review")   # the page's own line stays
        self.panel.model.load()
        self.panel.model.load_mine()
        self.assertEqual(len(self.notes), 1, "not on every refresh")

    def test_remembered_across_restarts_and_said_again_for_a_new_hide(self):
        from sharever_connect.views.ui_state import UiState
        self.hide()
        self.panel.model.load()
        self.assertEqual(len(self.notes), 1)
        self.ctx.ui = UiState(self.store, self.store.load())   # Connect started again
        self.assertEqual(len(self.ctx.ui.mods_hidden_noticed), 1)
        mods_community.CommunityPanel(self.ctx).model.load()
        self.assertEqual(len(self.notes), 1, "not again after a restart")
        self.hide(at="2026-12-23T10:00:00Z")   # restored, then hidden again
        self.panel.model.load()
        self.assertEqual(len(self.notes), 2)

    def test_the_mods_page_reading_your_lists_tells_it_too_but_only_once(self):
        self.hide()
        model = mods_page.ModsModel(self.ctx)
        model.load("mine")
        self.assertEqual(len(self.notes), 1)
        model.load("mine")
        self.panel.model.load()
        self.assertEqual(len(self.notes), 1)

    def test_other_hides_and_an_asked_review_say_nothing(self):
        for reason in ("rules", "spam", "blocked"):
            self.hide(reason, at=f"2026-12-22T09:0{len(reason)}:00Z")
            self.panel.model.load()
        self.hide(asked=True, at="2026-12-22T11:00:00Z")
        self.panel.model.load()
        self.assertEqual(self.notes, [])
        self.assertIn(f"{self.made.id}@2026-12-22T11:00:00Z", self.ctx.ui.mods_hidden_noticed)

    def test_ask_for_review_opens_the_review_for_that_list(self):
        self.hide()
        self.panel.model.load()
        note, = self.notes
        opened, tabs = [], []
        view = SimpleNamespace(community=self.panel, show_tab=tabs.append)
        self.ctx.window = SimpleNamespace(views=[None] * mods_community.MODS + [view])
        self.ctx.open_view = opened.append
        asked = []
        with mock.patch.object(mods_community.CommunityPanel, "ask_review", lambda panel, item: asked.append(item)):
            note.run()
        self.assertEqual((opened, tabs), ([mods_community.MODS], ["community"]))
        self.assertEqual([item.id for item in asked], [self.made.id])
        self.server.lists[self.made.id]["hidden"]["reviewAsked"] = True   # asked meanwhile, on another PC
        self.panel.model.load_mine()
        with mock.patch.object(mods_community.CommunityPanel, "ask_review", lambda panel, item: asked.append(item)):
            note.run()
        self.assertEqual(len(asked), 1, "the tab says where it stands; no second review")

    def test_bad_stored_values_are_refused(self):
        from sharever_connect import local
        self.assertTrue(local.valid_preference("mods_hidden_noticed", (f"{self.made.id}@2026-12-22T09:00:00Z",)))
        self.assertFalse(local.valid_preference("mods_hidden_noticed", ("nope",)))
        self.assertFalse(local.valid_preference("mods_hidden_noticed", (f"{self.made.id}@x",) * 21))


# Boards M11-M13 (22 Dec) ------------------------------------------------------------------------------------------
class BoardCommunityTests(CommunityBase):
    """M11: no empty band, the order as a framed dropdown, Report as a flag, Nothing matches with Clear the filters."""

    def shown(self):
        self.panel.resize(1180, 1000)
        self.panel.show()
        self.addCleanup(self.panel.hide)
        APP.processEvents()

    def test_no_empty_band_under_the_tags(self):
        self.public_list("me", "My weekend")
        self.public_list("bence", "Primal pack")
        self.open()
        self.shown()
        under_tags = self.panel.tag_host.geometry().bottom()
        self.assertLess(self.panel.yours.geometry().top() - under_tags, 40)
        own, = self.panel.own_cards
        self.assertLess(own.height(), 120, "your list's card is as tall as its words")
        self.server.offline = True
        offline = mods_community.CommunityPanel(self.ctx)
        offline.resize(1180, 1000)
        offline.show()
        self.addCleanup(offline.hide)
        offline.model.load()
        APP.processEvents()
        self.assertTrue(offline.state.isVisible())
        self.assertLess(offline.state.geometry().top() - offline.tag_host.geometry().bottom(), 40)

    def test_the_order_is_a_framed_dropdown_with_its_chevron_on_the_right(self):
        from sharever_connect.theme import Select
        self.open()
        self.shown()
        sort = self.panel.sort_button
        self.assertIsInstance(sort, Select)
        self.assertEqual([sort.itemText(i) for i in range(sort.count())], ["Most followed", "Newest"])
        self.assertGreater(sort.chevron.x(), sort.width() // 2)
        self.assertEqual(sort.focusPolicy(), Qt.FocusPolicy.NoFocus)
        sort.choose(1)
        body = [b for p, b in self.server.calls if p == "modlists/list" and b["scope"] == "community"][-1]
        self.assertEqual(body["sort"], "newest")
        self.assertEqual(sort.currentText(), "Newest")

    def test_no_action_sits_alone_on_its_own_row(self):
        """22 Dec (shot 08): Report wrapped alone onto a third row under Follow, Save a copy and See mods. Report is
        a quiet flag with its word at the card's top right; the actions under the tags never leave one button alone
        on a row, as wide as a card is at a 1280 and a 1024 window."""
        from types import SimpleNamespace

        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QPushButton
        self.public_list("bence", "Primal pack", tags=("pve", "qol"))
        self.open()
        item = self.card("Primal pack").item
        panel = SimpleNamespace(model=self.panel.model, save_copy=lambda _i: None, report=lambda _i: None,
                                open_list=lambda _i: None)
        for width in (441, 671):   # the card at a 1280 window (two a row) and at 1024 (one a row)
            with self.subTest(width=width):
                card = mods_community.CommunityCard(item, panel)
                self.addCleanup(card.deleteLater)
                card.resize(width, card.heightForWidth(width) if card.hasHeightForWidth() else 260)
                card.show()
                for _ in range(3):
                    APP.processEvents()
                card.resize(width, max(card.height(), card.layout().totalHeightForWidth(width)))
                APP.processEvents()
                self.assertIn("See mods", card.buttons)
                rows = {}
                for control in card.findChildren(QPushButton):
                    if control.isVisibleTo(card):
                        rows.setdefault(control.mapTo(card, QPoint(0, 0)).y(), []).append(control.text())
                report = card.buttons["Report"]
                top = report.mapTo(card, QPoint(0, 0)).y()
                # Under the name, which has the card's whole top line (22 Dec, shot 08: "Scorched survival hard m…"
                # beside the followers and Report), and above the facts: still in the card's head
                self.assertGreaterEqual(top, card.name.mapTo(card, QPoint(0, card.name.height())).y(),
                                        "Report under the name")
                self.assertLess(top, card.facts.mapTo(card, QPoint(0, 0)).y(), "Report above the facts")
                self.assertGreater(report.mapTo(card, QPoint(0, 0)).x(), card.name.mapTo(card, QPoint(0, 0)).x(),
                                   "right of the name")
                actions = [words for y, words in rows.items() if y != top]
                self.assertTrue(all(len(words) > 1 for words in actions) or len(actions) == 1,
                                f"a button alone on its row: {rows}")

    def test_a_long_name_is_never_cut_beside_the_followers_and_report(self):
        """22 Dec (shot 08): "Scorched survival hard m…" was cut because Report and the follower count shared its
        line. The name has the card's whole top line and wraps; the count and Report sit on the line under it."""
        from types import SimpleNamespace

        from PySide6.QtCore import QPoint
        name = "Scorched survival hard mode with the friends"
        self.public_list("bence", name, tags=("pve",))
        self.open()
        item = self.card(name).item
        panel = SimpleNamespace(model=self.panel.model, save_copy=lambda _i: None, report=lambda _i: None,
                                open_list=lambda _i: None)
        for width in (441, 671):
            with self.subTest(width=width):
                card = mods_community.CommunityCard(item, panel)
                self.addCleanup(card.deleteLater)
                card.resize(width, 300)
                card.show()
                APP.processEvents()
                card.resize(width, card.layout().totalHeightForWidth(width))
                APP.processEvents()
                self.assertTrue(card.name.wordWrap())
                self.assertEqual(card.name.text(), name)
                self.assertGreaterEqual(card.name.height(), card.name.heightForWidth(card.name.width()),
                                        "every line of the name shows")
                self.assertLessEqual(card.name.heightForWidth(card.name.width()),
                                     2 * card.name.fontMetrics().lineSpacing() + 4, "two lines at most")
                name_bottom = card.name.mapTo(card, QPoint(0, card.name.height())).y()
                for widget in (card.followers, card.buttons["Report"]):
                    self.assertGreaterEqual(widget.mapTo(card, QPoint(0, 0)).y(), name_bottom)

    def test_report_is_a_small_flag_with_its_word(self):
        self.public_list("bence", "Primal pack")
        self.open()
        report = self.card("Primal pack").buttons["Report"]
        self.assertEqual((report.text(), report.property("glyph"), report.property("scale")),
                         ("Report", "Flag", "small"))

    def test_followers_show_with_their_icon(self):
        self.public_list("bence", "Primal pack")
        self.open()
        card = self.card("Primal pack")
        people = [w for w in card.findChildren(QLabel) if w.pixmap() is not None and not w.pixmap().isNull()]
        self.assertTrue(people, "an icon by the count")
        self.assertEqual(card.followers.text(), "0")

    def test_nothing_matches_offers_clear_the_filters(self):
        self.public_list("bence", "Primal pack", tags=("pve",))
        self.open()
        self.panel.search.setText("zzz")
        self.panel.search.returnPressed.emit()
        self.panel.pick_kind("world")
        self.panel.pick_tag("pvp")
        self.assertEqual(self.panel.state.title.text(), "Nothing matches")
        self.panel.state.buttons["Clear the filters"].click()
        body = [b for p, b in self.server.calls if p == "modlists/list" and b["scope"] == "community"][-1]
        self.assertFalse({"q", "kind", "tag"} & set(body))
        self.assertEqual(self.panel.search.text(), "")
        self.assertEqual(self.panel.kinds.current, "")
        self.assertEqual([card.item.name for card in self.panel.cards], ["Primal pack"])
        self.assertTrue(self.panel.state.isHidden())


class BoardReportsTests(NoticeBase):
    """M12: back in Community once per restore, the badge's data, and the counters' real limits."""

    def restore(self):
        self.as_user("abel")
        self.server.admin = True
        self.api.admin_action(self.made.id, "restore")
        self.server.admin = False
        self.as_user("me")

    def test_back_in_community_is_told_once_per_restore(self):
        self.hide()
        self.panel.model.load()
        self.assertEqual([note.kind for note in self.notes], ["mods_review"])
        self.api.ask_review(self.made.id, "It is fine")
        self.restore()
        self.panel.model.load()
        back = self.notes[-1]
        self.assertEqual((back.kind, back.title, back.tone, back.page),
                         ("mods_restored", "Lost Island starter is back in Community", "success", mods_community.MODS))
        self.assertEqual(back.body, mods_community.BACK_IN_LINE)
        self.panel.model.load()
        mods_page.ModsModel(self.ctx).load("mine")
        self.assertEqual(len(self.notes), 2, "once per restore")
        self.hide(at="2026-12-24T09:00:00Z")   # hidden again later, and restored again
        self.panel.model.load()
        self.restore()
        self.panel.model.load()
        self.assertEqual([note.kind for note in self.notes], ["mods_review", "mods_restored", "mods_review",
                                                               "mods_restored"])

    def test_a_list_never_seen_hidden_says_nothing(self):
        self.panel.model.load()
        self.assertEqual(self.notes, [])

    def test_the_counters_read_each_routes_limit(self):
        reason_max = mods_api.REQUESTS["modlists/report"]["properties"]["reason"]["maxLength"]
        note_max = mods_api.REQUESTS["modlists/review"]["properties"]["note"]["maxLength"]
        self.assertEqual(mods_community.NOTE_MAX, note_max)
        longest = max(len(title) for _key, title in mods_moderation.REASONS)
        self.assertEqual(mods_community.WORDS_MAX, reason_max - longest - 2)
        for key, _title in mods_moderation.REASONS:   # the most words fit every reason, whole
            text = mods_moderation.report_reason(key, "x" * mods_community.WORDS_MAX)
            self.assertTrue(text.endswith("x" * mods_community.WORDS_MAX))
            self.assertTrue(mods_api.valid_request("modlists/report", {"id": self.made.id, "reason": text}))
        item = self.panel.model.mine[0] if self.panel.model.mine else self.made
        report = mods_community.ReportDialog(self.panel, self.panel.model, item, self.panel.toast)
        self.assertEqual((report.counter.text(), report.words.maxLength()),
                         (f"0 / {mods_community.WORDS_MAX}", mods_community.WORDS_MAX))
        review = mods_community.ReviewDialog(self.panel, self.panel.model, item, self.panel.toast)
        self.assertEqual(review.counter.text(), f"0 / {note_max}")


class BadgeTests(Base):
    def window(self):
        return SimpleNamespace(ctx=self.ctx)

    def test_the_badge_is_the_waiting_count_for_an_admin_only(self):
        made = self.public_list("lilla", "Lost Island starter")
        for user in ("kata", "varga"):
            self.as_user(user)
            self.api.report(made.id, "Spam or advertising")
        window = self.window()
        gate = mods_admin.gate_of(window)
        heard = []
        gate.changed.connect(heard.append)
        self.as_user("bence")
        self.assertFalse(mods_admin.refresh_count(window))   # a player: nothing asked, no badge
        self.assertEqual((gate.badge, heard), (0, []))
        self.features.admin = True
        self.as_user("abel")
        self.assertTrue(mods_admin.refresh_count(window, force=True))
        self.assertEqual((gate.badge, heard), (1, [1]))
        self.assertFalse(mods_admin.refresh_count(window))   # once a minute at most
        self.server.moderation_live = False
        other = self.window()
        mods_admin.refresh_count(other, force=True)   # the routes don't answer yet: no badge
        self.assertEqual(mods_admin.gate_of(other).badge, 0)


class BoardAdminTests(AdminBase):
    """M13: Open and Decided tabs, Close always in sight, the cards scroll."""

    def test_open_and_decided_tabs(self):
        dialog = mods_admin.ReportedLists(None, self.api, lambda *a: self.toasts.append(a))
        self.assertEqual(list(dialog.tabs.tabs), ["open", "decided"])
        self.assertEqual(dialog.tabs.tabs["open"].text(), "Open · 2")
        self.assertEqual(len(dialog.cards), 2)
        lost = next(card for card in dialog.cards if card.case.list.id == self.made.id)
        lost.buttons["Keep hidden"].click()
        self.assertEqual(dialog.tabs.tabs["open"].text(), "Open · 1")
        self.assertNotIn(self.made.id, [card.case.list.id for card in dialog.cards])
        dialog.show_tab("decided")
        decided, = dialog.cards
        self.assertEqual(decided.case.list.id, self.made.id)
        self.assertEqual(decided.state.text.text(), "Hidden after reports")
        self.assertIn("Restore", decided.buttons)
        self.assertFalse(dialog.count.isVisibleTo(dialog))
        dialog.show_tab("open")
        self.assertEqual([card.case.list.id for card in dialog.cards], [self.arena.id])

    def test_many_cases_scroll_and_close_stays_in_sight(self):
        for index in range(4):
            made = self.public_list("lilla", f"Extra {index}")
            for user in ("kata", "varga", "bence"):
                self.as_user(user)
                self.server.used["reports"] = 0
                self.api.report(made.id, "Spam or advertising")
        self.as_user("abel")
        parent = QWidget()
        parent.resize(1180, 820)
        parent.show()
        self.addCleanup(parent.hide)
        dialog = mods_admin.ReportedLists(parent, self.api, lambda *a: None)
        dialog.show()
        self.addCleanup(dialog.hide)
        APP.processEvents()
        screen = dialog.screen().availableGeometry()
        self.assertLessEqual(dialog.height(), int(screen.height() * 0.9))
        close = dialog.confirm_button
        self.assertEqual(close.text(), "Close")
        self.assertTrue(close.isVisible())
        self.assertTrue(dialog.rect().contains(close.geometry()), "Close is never cut off")
        self.assertGreater(dialog.scroll.verticalScrollBar().maximum(), 0, "the cards scroll")
        self.assertGreaterEqual(dialog.scroll.height(), mods_admin.SCROLL_MIN)

    def test_the_reporter_age_is_not_shown_while_the_server_does_not_send_it(self):
        dialog = mods_admin.ReportedLists(None, self.api, lambda *a: None)
        lost = next(card for card in dialog.cards if card.case.list.id == self.made.id)
        self.assertEqual([row.who.text() for row in lost.rows], ["Bence", "Varga", "kata_92"])
        self.assertFalse(any("days old" in row.who.text() for row in lost.rows))


# Server fields from website 644e04b: present, null and absent ---------------------------------------------------
class ListSizeTests(CommunityBase):
    SIZES = {S_PLUS.id: 7 * 1024 ** 3, PRIMAL.id: 104_857_600, ETERNAL.id: 1024 ** 3 // 2}

    def facts(self, name):
        self.open()
        return self.card(name).facts.text()

    def test_community_cards_show_the_size_only_when_it_is_known(self):
        self.public_list("bence", "Primal pack")
        self.assertRegex(self.facts("Primal pack"), r"^3 mods · published \d+ Dec$")   # absent: as before
        self.server.steam_sizes = dict(self.SIZES)
        self.assertRegex(self.facts("Primal pack"), r"^3 mods · 7.6 GB · published \d+ Dec$")   # present
        del self.server.steam_sizes[PRIMAL.id]
        self.assertRegex(self.facts("Primal pack"), r"^3 mods · published \d+ Dec$")   # null: one size unknown
        self.assertIsNone(self.card("Primal pack").item.size_bytes)

    def test_my_lists_cards_show_it_too_and_get_never_has_it(self):
        made = self.api.save(name="Island weekend", mods=[S_PLUS])
        self.server.steam_sizes = dict(self.SIZES)
        model = mods_page.ModsModel(self.ctx)
        model.load("mine")
        item, = model.lists["mine"].lists
        self.assertEqual(item.size_bytes, 7 * 1024 ** 3)
        self.assertIn("· 7 GB ·", mods_page.list_line(item))
        card = mods_page.ListCard(item, ())
        self.assertIn("7 GB", card.line.text())
        self.assertIsNone(self.api.get(made.id).size_bytes)   # modlists/get doesn't carry it
        self.server.steam_sizes = None
        model.load("mine")
        self.assertNotIn("GB", mods_page.list_line(model.lists["mine"].lists[0]))

    def test_zero_says_empty_only_where_nothing_else_says_so(self):
        from sharever_connect.views.mods_parts import size_part
        world = SimpleNamespace(kind="world", size_bytes=0)
        self.assertEqual(size_part(world, ("0 mods",)), "")
        self.assertEqual(size_part(world, ()), "Empty")
        self.assertEqual(size_part(SimpleNamespace(kind="settings", size_bytes=0), ()), "")
        for odd in (None, -1, True, "12", 1.5):
            self.assertEqual(size_part(SimpleNamespace(kind="mods", size_bytes=odd), ()), "")
        self.assertIsNone(mods_api.ListSummary.read({**self.base_doc(), "sizeBytes": True}).size_bytes)
        self.assertEqual(mods_api.ListSummary.read({**self.base_doc(), "sizeBytes": 0}).size_bytes, 0)

    @staticmethod
    def base_doc():
        return {"id": "0b5c1f0e-1d2a-4c3b-9e8f-0123456789ab", "kind": "mods", "name": "x", "revision": 1,
                "visibility": "public"}


class ReporterAgeTests(AdminBase):
    def lost(self):
        dialog = mods_admin.ReportedLists(None, self.api, lambda *a: None)
        return next(card for card in dialog.cards if card.case.list.id == self.made.id)

    def test_the_account_age_shows_only_when_sent(self):
        from datetime import datetime, timedelta, timezone
        self.assertEqual([row.who.text() for row in self.lost().rows], ["Bence", "Varga", "kata_92"])   # absent
        now = datetime.now(timezone.utc)
        self.server.created_at = {"kata": (now - timedelta(days=34, hours=1)).isoformat().replace("+00:00", "Z"),
                                  "varga": None}   # bence: not in it, so null too
        rows = self.lost().rows
        self.assertEqual([row.who.text() for row in rows], ["Bence", "Varga", "kata_92 · account 34 days old"])
        texts = " ".join(w.text() for row in rows for w in row.findChildren(QLabel))
        for user in ("kata", "varga", "bence"):
            self.assertNotIn(self.server.user_id(user), texts)   # the account id is never shown

    def test_age_words(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        self.assertEqual(mods_admin.account_age("2026-12-21T10:00:00Z", now), "account 1 day old")
        self.assertEqual(mods_admin.account_age("2026-12-22T11:00:00+00:00", now), "account 0 days old")
        for odd in (None, "", "yesterday", 12):
            self.assertEqual(mods_admin.account_age(odd, now), "")
        young = mods_api.Report.read({"reason": "Spam or advertising", "reporter": "Zsolt_K", "counted": False,
                                      "reporterCreatedAt": "2026-12-19T12:00:00Z"})
        self.assertEqual(mods_admin.reporter_line(young, now), "Zsolt_K · account 3 days old · doesn’t count yet")
        self.assertIsNone(mods_api.Report.read({"reason": "x", "reporterCreatedAt": "soon"}).reporter_created_at)


# Invisible -------------------------------------------------------------------------------------------------------
class FlowTests(unittest.TestCase):
    """The tag row wraps, and what holds it makes room for every row: nothing under it is squeezed."""

    def test_a_wrapped_flow_asks_for_its_wrapped_height(self):
        from PySide6.QtWidgets import QVBoxLayout
        top = QWidget()
        self.addCleanup(top.deleteLater)
        column = QVBoxLayout(top)
        column.setContentsMargins(0, 0, 0, 0)
        host = QWidget()
        flow = mods_community.Flow(host, spacing=6)
        for _ in range(8):
            chip = QWidget()
            chip.setFixedSize(90, 20)
            flow.addWidget(chip)
        column.addWidget(host)
        under = QLabel("Cozy builders")
        column.addWidget(under)
        self.assertTrue(flow.hasHeightForWidth())
        self.assertEqual(flow.heightForWidth(800), 20)
        self.assertEqual(flow.heightForWidth(300), 3 * 20 + 2 * 6)   # three a row
        top.resize(300, 10)   # shorter than it needs: a window as short as its minimum
        top.show()
        for _ in range(5):
            APP.processEvents()
        self.assertEqual(host.minimumSizeHint().height(), 72, "the wrapped rows, not one")
        self.assertGreaterEqual(top.minimumSizeHint().height(), 72 + under.sizeHint().height())
        top.resize(800, top.minimumSizeHint().height())
        for _ in range(5):
            APP.processEvents()
        self.assertEqual(host.minimumSizeHint().height(), 20, "one row again once it fits")
        self.assertGreaterEqual(under.height(), under.sizeHint().height())


class PresenceTests(unittest.TestCase):
    def test_modes_words_and_what_counts_as_offline(self):
        old = SimpleNamespace(appear_offline=True)
        self.assertFalse(presence.modes_live(old))
        self.assertEqual((presence.current(old), presence.footer_word(old)), ("offline", "Appear offline"))
        new = SimpleNamespace(appear_offline=False, presence_mode="invisible")
        self.assertTrue(presence.modes_live(new))
        self.assertEqual((presence.current(new), presence.footer_word(new)), ("invisible", "Invisible"))
        presence.keep(new, "offline")
        self.assertEqual((new.presence_mode, new.appear_offline), ("offline", True))
        presence.keep(new, "invisible")
        self.assertEqual((new.presence_mode, new.appear_offline), ("invisible", False))   # still hosts and joins
        presence.keep(new, "away")
        self.assertEqual(new.presence_mode, "invisible")

    def test_the_client_sends_the_mode_and_reads_the_answer(self):
        from tests.test_social import client
        from sharever_connect.social import SocialError

        social, opener = client({"presence/set": {"presenceMode": "invisible", "appearOffline": True}})
        self.assertEqual(social.set_presence_mode("invisible"), "invisible")
        self.assertEqual(opener.requests[-1][1], {"mode": "invisible"})
        with self.assertRaises(SocialError):
            social.set_presence_mode("away")
        self.assertEqual(len(opener.requests), 1)
        odd, _ = client({"presence/set": {"ok": True}})
        with self.assertRaises(SocialError) as caught:
            odd.set_presence_mode("online")
        self.assertEqual(caught.exception.code, "bad_answer")
        live, _ = client({"presence/set": {"appearOffline": False, "hostOptOut": False, "mode": "invisible"}})
        self.assertEqual(live.set_presence_mode("invisible"), "invisible")   # the live 0078 answer
        old, _ = client({"presence/set": {"appearOffline": False, "hostOptOut": False}})
        with self.assertRaises(SocialError):
            old.set_presence_mode("invisible")   # no mode back: never shown as Online by mistake


class HeartbeatPresenceTests(unittest.TestCase):
    from tests.test_device import DeviceTests as _Device
    setUp = _Device.setUp
    reply = _Device.reply
    heartbeat = _Device.heartbeat
    seed = _Device.seed

    def test_presence_mode_in_the_heartbeat_and_invisible_is_not_offline(self):
        changes = []
        self.session.on_change = changes.append
        self.session.command_worker_enabled = True
        self.seed()
        self.heartbeat(5, minor=6)
        self.f.advance(5)
        self.heartbeat(5, minor=6)
        self.f.advance(5)
        self.assertIsNone(self.session.presence_mode)
        sent = self.f.requests[-1][1]["reported"]["capabilities"]["features"]
        self.assertIn("presenceModes", sent)   # 0078: only then do heartbeats carry presenceMode
        before = len(changes)
        self.heartbeat(5, minor=6, presenceMode="invisible", appearOffline=True)
        self.assertEqual(self.session.presence_mode, "invisible")
        self.assertIs(self.session.appear_offline, False)   # Invisible hosts and joins
        self.assertGreater(len(changes), before)
        self.f.advance(5)
        self.heartbeat(5, minor=6, presenceMode="offline")
        self.assertIs(self.session.appear_offline, True)
        self.f.advance(5)
        self.heartbeat(5, minor=6, presenceMode="away", appearOffline=False)   # unknown: as before 0.5.0
        self.assertIsNone(self.session.presence_mode)
        self.assertIs(self.session.appear_offline, False)


class AccountMenuTests(unittest.TestCase):
    """The account menu by the name (board M21), in the real window."""

    @classmethod
    def setUpClass(cls):
        apply_theme(APP)

    def make(self, minor=6):
        from tests.test_social import FakeClient, session
        from tests.test_ui import IDLE, ScreenTests as Screens
        from sharever_connect.social_qt import SocialModel

        class Fake(FakeClient):
            def set_presence_mode(self, mode):
                self._call("set_presence_mode", mode)
                return mode

        self.fake = Fake()
        self.model = SocialModel(self.fake, session(minor))
        self.addCleanup(self.model.close)
        self.screens = Screens("run")
        self.screens.app = APP
        self.addCleanup(self.screens.doCleanups)
        window = self.screens.make(IDLE, social=self.model)
        window.ctx.toast = lambda *args, **kwargs: None
        return window

    def settle(self, timeout=5):
        deadline = time.monotonic() + timeout
        while self.model.busy and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(0.005)
        APP.processEvents()

    def tearDown(self):
        import gc
        gc.collect()

    def test_three_choices_once_the_site_sends_presence_mode(self):
        window = self.make()
        self.model.session.appear_offline = False
        window.update_account()
        texts = [a.text() for a in window.account_menu.actions() if a.text() and a.isVisible()]
        self.assertEqual(texts[:2], ["Online", "Appear offline"])   # an older site: two choices as before
        self.model.session.presence_mode = "online"
        window.update_account()
        texts = [a.text() for a in window.account_menu.actions() if a.text() and a.isVisible()]
        self.assertEqual(texts[:3], ["Online", "Invisible", "Offline"])
        self.assertEqual(window.presence_text.text(), presence.DETAILS["online"])
        window.invisible_action.trigger()
        self.assertFalse(window.invisible_action.isEnabled())   # one change at a time
        self.settle()
        self.assertEqual(self.fake.calls[-1], ("set_presence_mode", "invisible"))
        self.assertEqual(self.model.session.presence_mode, "invisible")
        self.assertIs(self.model.session.appear_offline, False)
        self.assertTrue(window.invisible_action.isChecked())
        self.assertEqual(window.account_detail.text(), "Invisible")
        self.assertEqual(window.account_dot.tone, "neutral")
        self.assertFalse(window.appearing_offline())            # hosting and joining stay on
        self.assertEqual(window.presence_text.text(), presence.DETAILS["invisible"])
        window.change_appear_offline(True)                     # "Go offline" from elsewhere: the mode
        self.settle()
        self.assertEqual(self.fake.calls[-1], ("set_presence_mode", "offline"))
        self.assertTrue(window.appearing_offline())
        self.assertEqual(window.account_detail.text(), "Offline")
        window.online_action.trigger()
        self.settle()
        self.assertEqual(self.fake.calls[-1], ("set_presence_mode", "online"))
        self.assertEqual(window.account_dot.tone, "success")

    def test_the_reported_lists_row_stays_hidden_for_a_player(self):
        window = self.make()
        window.show_account_menu()
        self.assertFalse(window.reported_action.isVisible())
        window.account_menu.close_popup()

    def reported_row(self, window):
        from sharever_connect.popover import MenuRow
        return next(row for row in window.account_menu.findChildren(MenuRow) if row.action is window.reported_action)

    def test_an_admin_sees_the_waiting_count_on_reported_lists_and_a_player_never_does(self):
        asked = []

        def now(owner, key, work, done):
            done(work())

        server = SimpleNamespace(admin_reported=lambda: asked.append("admin-reported") or SimpleNamespace(open=4))
        player = self.make()
        admins = []   # the ctx of each admin's window (sharever.app's features say admin)
        with mock.patch.object(mods_admin, "read_later", now), \
                mock.patch.object(mods_admin, "api_for", lambda ctx: server), \
                mock.patch.object(mods_admin, "is_admin", lambda ctx: ctx in admins):
            player.show_account_menu()
            self.assertFalse(player.reported_action.isVisible(), "a player never sees the row")
            self.assertFalse(player.reported_action.property("badge"), "nor a count")
            self.assertEqual(asked, [], "a player's menu asks sharever.app nothing")
            player.account_menu.close_popup(animate=False)

            admin = self.make()
            admins.append(admin.ctx)
            admin.show_account_menu()
            admin.account_menu.motion.finish()
            APP.processEvents()
            self.assertEqual(asked, ["admin-reported"], "the gate's own read, once")
            self.assertTrue(admin.reported_action.isVisible())
            self.assertEqual(admin.reported_action.property("badge"), 4)
            row = self.reported_row(admin)
            self.assertTrue(row.badge.isVisibleTo(row))
            self.assertEqual(row.badge.text(), "4")
            admin.account_menu.close_popup(animate=False)
            mods_admin.gate_of(admin).set(open_count=1)   # a case decided in Reported lists
            self.assertEqual(admin.reported_action.property("badge"), 1)
            admin.show_account_menu()
            admin.account_menu.motion.finish()
            APP.processEvents()
            self.assertEqual(asked, ["admin-reported"], "no second read within the minute")
            self.assertEqual(self.reported_row(admin).badge.text(), "1")
            admin.account_menu.close_popup(animate=False)
            mods_admin.gate_of(admin).set(open_count=0)
            self.assertEqual(admin.reported_action.property("badge"), 0)


if __name__ == "__main__":
    unittest.main()
