"""The Mods page (Mods 0.5.0, part A) against the local fake of sharever.app's routes: the head and tabs, every
state of a tab (not live, loading, empty, offline, error), lists and their cards, a list's own screen (edit, save,
the save conflict, history), sharing and codes, following and What changed, and Use in a world. Nothing here
reaches the network; dialogs never block (exec is replaced)."""

import os
import re
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QSize
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QApplication, QBoxLayout, QPushButton

from sharever_connect import mods_api
from sharever_connect.components import Dialog, apply_theme
from sharever_connect.mods_api import ModEntry
from sharever_connect.views import mod_sheet, mods_dialogs, mods_list, mods_page, mods_parts
from sharever_connect.workshop_search import SearchPage, WorkshopItem
from tests.fake_mods_server import FakeModsServer

APP = QApplication.instance() or QApplication([])
S_PLUS = ModEntry("731604991", "Structures Plus (S+)")
PRIMAL = ModEntry("839162288", "Primal Fear")
ETERNAL = ModEntry("893735676", "ARK Eternal")
SPYGLASS = ModEntry("1404697612", "Awesome Spyglass!")
WORLD = "0b6a9a1e-3c3f-4a55-9d3e-7d3c1b2a4f10"


def now(owner, key, work, done):
    done(work())


class Features:
    def __init__(self):
        self.live = True

    def has(self, name):
        return self.live and name == "modlists"


class WorldSite:
    """worlds/get and worlds/update as social.call answers them, for Use in a world."""

    def __init__(self):
        self.revision, self.mods, self.calls, self.stale = 4, [], [], 0

    def call(self, path, body, callback, _words=""):
        self.calls.append((path, body))
        if path == "worlds/get":
            callback({"worldId": body["worldId"], "revision": self.revision, "mods": self.mods}, None, None)
        elif self.stale:
            self.stale -= 1
            self.revision += 1
            callback(None, "The world changed.", "stale_revision")
        elif body["expectedRevision"] != self.revision:
            callback(None, "The world changed.", "stale_revision")
        else:
            self.revision += 1
            self.mods = body["mods"]
            callback({"revision": self.revision}, None, None)
        return True


class SheetLookup:
    """mods/lookup for a details sheet in these tests: knows nothing more than the card."""

    def items(self, ids):
        return {}


class Base(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)
        patches = [mock.patch.object(mods_page, "read_later", now), mock.patch.object(mod_sheet, "read_later", now),
                   mock.patch.object(Dialog, "exec", lambda dialog: self.fake_exec(dialog))]
        for target in (mods_page, mods_list, mods_dialogs):
            patches.append(mock.patch.object(target, "confirm", self.fake_confirm))
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.dialogs, self.confirms, self.answer = [], [], True
        self.server = FakeModsServer(friends={"friend"})
        self.server.names["friend"] = "Bence"
        self.server.worlds[WORLD] = {}
        self.features = Features()
        self.toasts = []
        self.site = WorldSite()
        self.ctx = SimpleNamespace(social=SimpleNamespace(features=self.features,
                                                          client=SimpleNamespace(mods_post=self.server.post)),
                                   toast=lambda title, body="", *a, **k: self.toasts.append((title, body)))
        self.pictures = mock.MagicMock()
        self.pictures.cached.return_value = None
        model = mods_page.ModsModel(self.ctx, worlds=lambda: [(WORLD, "Primal Sunday")], world_call=self.site.call)
        with mock.patch("sharever_connect.mod_pictures.shared", return_value=self.pictures):
            self.view = mods_page.ModsView(self.ctx, model)
        self.view.resize(1180, 820)
        self.api = mods_api.ModsApi(self.server.post)

    def fake_exec(self, dialog):
        self.dialogs.append(dialog)
        return 0

    def fake_confirm(self, parent, title, detail, action, **kwargs):
        self.confirms.append((title, action))
        return self.answer

    def friends_list(self, name="Bence’s Primal pack", mods=(PRIMAL, S_PLUS)):
        made = self.api.save(name=name, mods=list(mods))
        code, _ = self.api.share(made.id)
        self.server.lists[made.id]["owner"] = "friend"
        return made, code

    def new_revision(self, list_id, mods):
        item = self.server.lists[list_id]
        item["revision"] += 1
        item["mods"] = [entry.to_json() for entry in mods]
        item["history"][item["revision"]] = {"description": "", "mods": item["mods"], "settings": None}

    def cards(self, scope):
        return self.view.cards[scope]

    def last(self, kind):
        return next(dialog for dialog in reversed(self.dialogs) if isinstance(dialog, kind))

    def texts(self, widget):
        from PySide6.QtWidgets import QLabel
        return [child.text() for child in widget.findChildren(QLabel) if child.text()]


class HeadAndStates(Base):
    def test_the_head_has_the_boards_tabs_and_enter_a_code(self):
        self.assertEqual([tab.text() for tab in self.view.tabs.tabs.values()],
                         ["Browse", "My lists", "Following", "Community"])
        self.assertEqual(self.view.heading.text(), "Mods")
        self.assertTrue(self.view.enter_code.isEnabled())
        self.assertTrue(self.view.panels["browse"].isVisibleTo(self.view))
        self.assertTrue(self.view.intro.isVisibleTo(self.view), "Browse says what to do before a search")

    def test_before_sharever_app_has_the_routes_only_browse_works_and_nothing_is_asked(self):
        self.features.live = False
        self.view.render()
        self.assertFalse(self.view.enter_code.isEnabled())
        self.view.show_tab("mine")
        state = self.view.states["mine"]
        self.assertTrue(state.isVisibleTo(self.view))
        self.assertEqual(state.detail.text(), mods_page.NOT_YET)
        self.assertFalse(self.view.new_list.isVisibleTo(self.view))
        self.assertEqual(self.server.calls, [])
        self.view.add_mod(WorkshopItem("731604991", "Structures Plus (S+)"))
        self.assertEqual(self.toasts[-1][0], "Lists aren’t ready yet")
        self.assertEqual(self.server.calls, [])

    def test_loading_shows_the_skeleton_then_the_lists(self):
        held = []
        with mock.patch.object(mods_page, "read_later", lambda owner, key, work, done: held.append((work, done))):
            self.view.show_tab("mine")
        self.assertTrue(self.view.skeletons["mine"].isVisibleTo(self.view))
        self.assertFalse(self.view.states["mine"].isVisibleTo(self.view))
        work, done = held[0]
        done(work())
        self.assertFalse(self.view.skeletons["mine"].isVisibleTo(self.view))
        self.assertEqual(self.view.states["mine"].title.text(), "No lists yet")

    def test_empty_tabs_say_what_to_do_with_a_button(self):
        self.view.show_tab("mine")
        state = self.view.states["mine"]
        self.assertEqual(state.title.text(), "No lists yet")
        self.assertIn("New list", state.buttons)
        self.view.show_tab("following")
        state = self.view.states["following"]
        self.assertEqual(state.title.text(), "Not following anything yet")
        self.assertEqual(list(state.buttons), ["Enter a code", "Open Community"])
        state.buttons["Open Community"].click()
        self.assertEqual(self.view.tab, "community")

    def test_offline_is_a_calm_state_with_try_again(self):
        self.server.offline = True
        self.view.show_tab("following")
        state = self.view.states["following"]
        self.assertEqual((state.title.text(), state.detail.text()), mods_page.OFFLINE)
        self.server.offline = False
        state.buttons["Try again"].click()
        self.assertEqual(state.title.text(), "Not following anything yet")

    def test_a_server_error_and_signed_out_have_their_own_words(self):
        self.server.fail["modlists/list"] = (500, {"error": "server_error"})
        self.view.show_tab("mine")
        self.assertEqual(self.view.states["mine"].title.text(), "sharever.app isn’t answering")
        self.server.fail["modlists/list"] = (401, {})
        self.view.model.load("mine")
        self.assertEqual(self.view.states["mine"].title.text(), "Signed out")
        self.assertEqual(self.view.states["mine"].buttons, {})

    def test_a_failed_action_is_a_toast_never_a_crash(self):
        self.server.fail["modlists/follow"] = (404, {"error": "not_found"})
        made, code = self.friends_list()
        self.view.model.follow(code=code)
        self.assertEqual(self.toasts[-1], ("Couldn’t do that", mods_page.ERRORS["not_found"]))

    def test_community_is_part_cs_panel(self):
        # Merged with part C: its live panel replaces the placeholder, and the page itself asks nothing for it.
        from sharever_connect.views.mods_community import CommunityPanel
        self.assertNotIn("community", [path for path, _ in self.server.calls])
        self.view.show_tab("community")
        panel = self.view.panels["community"]
        self.assertIsInstance(panel, CommunityPanel)
        self.assertTrue(panel.isVisibleTo(self.view))

    def test_no_page_words_use_we(self):
        texts = [mods_page.SUBTITLE, mods_page.NOT_YET, mods_page.FOLLOW_LINE, mods_page.LISTS_LINE,
                 mods_page.BROWSE_NOTE, *mods_page.SEARCH_FIRST, *mods_page.OFFLINE, *mods_page.ERRORS.values(),
                 mods_dialogs.CODE_LINE, mods_dialogs.NO_WORLDS, mods_dialogs.PUBLIC_NOTE, mods_list.FULL,
                 mods_list.NOT_KEPT, *(words for _, *words in mods_page.EMPTY.values() for words in words)]
        for text in texts:
            self.assertIsNone(re.search(r"\b(we|our|us)\b", text, re.I), text)


class MyLists(Base):
    def test_my_lists_show_their_count_cards_and_who_sees_them(self):
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL])
        self.view.show_tab("mine")
        self.assertEqual(self.view.tabs.tabs["mine"].text(), "My lists · 1")
        self.assertEqual(self.view.heads["mine"].text(), "1 list")
        card, = self.cards("mine")
        self.assertEqual(card.name.text(), "Starter")
        self.assertEqual(card.line.text(), "Mod list · 2 mods · saved 21\u00a0Dec")
        self.assertEqual(card.badge.text.text(), "Private")
        self.assertEqual(list(card.buttons), ["Use in a world", "Share", "Check", "More"])   # Check: part B
        self.assertEqual([words for words, _ in card.more_actions], ["Open", "Rename", "Duplicate", "Delete"])

    def test_a_small_window_puts_a_cards_buttons_under_its_words(self):
        self.api.save(name="Starter", mods=[S_PLUS])
        self.view.show_tab("mine")
        card, = self.cards("mine")
        self.assertEqual(card.flow.direction(), QBoxLayout.Direction.LeftToRight)
        self.view.resize(760, 640)
        self.view.resizeEvent(QResizeEvent(QSize(760, 640), QSize(1180, 820)))
        self.assertEqual(card.flow.direction(), QBoxLayout.Direction.TopToBottom)
        self.view.resizeEvent(QResizeEvent(QSize(1180, 820), QSize(760, 640)))
        self.assertEqual(card.flow.direction(), QBoxLayout.Direction.LeftToRight)

    def test_delete_asks_first_and_names_what_stays(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        self.view.show_tab("mine")
        self.answer = False
        self.cards("mine")[0].more("Delete")
        self.assertIn(made.id, self.server.lists)
        self.answer = True
        self.cards("mine")[0].more("Delete")
        self.assertNotIn(made.id, self.server.lists)
        self.assertEqual(self.confirms[-1], ("Delete Starter?", "Delete"))
        self.assertEqual(self.view.states["mine"].title.text(), "No lists yet")

    def test_a_deleted_list_stops_counting_in_browse_at_once(self):
        kept = self.api.save(name="Primal run", mods=[PRIMAL])
        gone = self.api.save(name="Old Primal", mods=[PRIMAL, S_PLUS])
        self.view.show_tab("mine")
        self.view.model.read_members()
        self.assertEqual(self.view.lists_words(PRIMAL.id), "In 2 of your lists")
        card = next(card for card in self.cards("mine") if card.item.id == gone.id)
        card.more("Delete")
        self.assertNotIn(gone.id, self.server.lists)
        self.assertEqual(self.view.lists_words(PRIMAL.id), "In Primal run")
        self.assertEqual(self.view.lists_words(S_PLUS.id), "")
        self.assertIn(kept.id, self.view.model.known)

    def test_a_list_deleted_on_the_site_stops_counting_when_your_lists_are_read(self):
        self.api.save(name="Primal run", mods=[PRIMAL])
        gone = self.api.save(name="Old Primal", mods=[PRIMAL])
        self.view.show_tab("mine")
        self.view.model.read_members()
        self.assertEqual(self.view.lists_words(PRIMAL.id), "In 2 of your lists")
        del self.server.lists[gone.id]   # deleted in the browser
        self.view.model.reload(("mine",))
        self.assertEqual(self.view.lists_words(PRIMAL.id), "In Primal run")

    def test_rename_and_duplicate(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        self.view.show_tab("mine")
        with mock.patch.object(mods_page.NameDialog, "ask", return_value="Island weekend"):
            self.cards("mine")[0].more("Rename")
        self.assertEqual(self.server.lists[made.id]["name"], "Island weekend")
        self.assertEqual(self.server.lists[made.id]["revision"], 2)
        self.cards("mine")[0].more("Duplicate")
        self.assertEqual(sorted(card.name.text() for card in self.cards("mine")),
                         ["Island weekend", "Island weekend (copy)"])

    def test_adding_a_mod_from_browse_makes_or_fills_your_list(self):
        mod = WorkshopItem("731604991", "Structures Plus (S+)")
        self.view.show_tab("mine")
        self.view.add_mod(mod)
        card, = self.cards("mine")
        self.assertEqual((card.name.text(), card.item.mod_count), ("My mods", 1))
        self.view.add_mod(WorkshopItem("839162288", "Primal Fear"))
        self.assertEqual(self.cards("mine")[0].item.mod_count, 2)
        self.view.add_mod(mod)   # already there: no second copy
        self.assertEqual(self.cards("mine")[0].item.mod_count, 2)

    def test_with_several_lists_browse_asks_which(self):
        self.api.save(name="One", mods=[S_PLUS])
        two = self.api.save(name="Two", mods=[S_PLUS])
        self.view.show_tab("mine")
        with mock.patch.object(mods_page.AddToList, "choose",
                               return_value=next(i for i in self.view.model.lists["mine"].lists if i.id == two.id)):
            self.view.add_mod(WorkshopItem("839162288", "Primal Fear"))
        self.assertEqual([m["id"] for m in self.server.lists[two.id]["mods"]], [S_PLUS.id, PRIMAL.id])
        self.assertEqual(self.toasts[-1], ("Added", "Primal Fear → Two"))

    def test_adding_a_mod_keeps_who_sees_the_list(self):
        # A save without visibility makes a list private again: a shared list stays shared after an add.
        made = self.api.save(name="Shared", mods=[S_PLUS], visibility="link", tags=["pve"])
        self.view.show_tab("mine")
        self.view.add_mod(WorkshopItem("839162288", "Primal Fear"))
        self.assertEqual([m["id"] for m in self.server.lists[made.id]["mods"]], [S_PLUS.id, PRIMAL.id])
        self.assertEqual(self.server.lists[made.id]["visibility"], "link")
        self.assertEqual(self.server.lists[made.id]["tags"], ["pve"], "a save without tags clears them (0078)")

    def test_a_mods_details_open_from_browse(self):
        self.api.save(name="Starter", mods=[S_PLUS])
        self.view.show_tab("mine")
        self.view.open_list(self.view.model.lists["mine"].lists[0])   # read it: Connect now knows what it holds
        self.view.close_list()
        item = WorkshopItem("731604991", "Structures Plus (S+)", "Orionsun", 1_200_000, 50 * 1024**2, 1764633600)
        self.view.search.show_page(SearchPage("plus", (item,), 1))
        result, = self.view.search.cards
        self.assertEqual(result.more.text(), "Details")
        self.view.search._workshop = SheetLookup()   # the sheet's lookup: never Steam in a test
        result.more.click()
        detail = self.view.sheet   # the one details sheet (board M02), over the page
        self.assertEqual(detail.heading.text(), "Structures Plus (S+)")
        self.assertEqual(detail.lists_pill.text.text(), "In 1 list of yours")
        self.assertIn("ID 731604991", " ".join(self.texts(detail)))
        self.assertTrue(detail.confirm_button.isEnabled())


class ListScreenTests(Base):
    def open_mine(self, mods=(S_PLUS, PRIMAL, ETERNAL), name="Starter"):
        made = self.api.save(name=name, mods=list(mods))
        self.view.show_tab("mine")
        self.cards("mine")[0].more("Open")
        return made, self.view.screen

    def test_a_list_opens_on_its_own_screen_with_its_mods_in_order(self):
        made, screen = self.open_mine()
        self.assertFalse(self.view.home.isVisibleTo(self.view))
        self.assertEqual(screen.title.text(), "Starter")
        self.assertEqual(screen.pill.text.text(), "Private")
        self.assertEqual(list(screen.tool_buttons)[:5], ["Use in a world", "Share", "History", "Rename", "Delete"])
        self.assertEqual([(row.place.text(), row.name.text()) for row in
                          sorted(screen.rows.values(), key=lambda r: int(r.place.text()))],
                         [("1", "Structures Plus (S+)"), ("2", "Primal Fear"), ("3", "ARK Eternal")])
        self.assertEqual(screen.count.text(), "3 mods")
        self.assertFalse(screen.bar.isVisibleTo(self.view), "nothing to save yet")
        self.assertTrue(self.view.back_one())
        self.assertIsNone(self.view.screen)
        self.assertTrue(self.view.home.isVisibleTo(self.view))

    def test_each_mod_row_shows_its_workshop_picture(self):
        from PySide6.QtGui import QPixmap
        held, arrived = QPixmap(40, 40), QPixmap(40, 40)
        self.pictures.cached.side_effect = lambda mod_id, side, ratio: held if mod_id == S_PLUS.id else None
        asked = []
        self.pictures.want_ids.side_effect = lambda owner, ids, side, ratio, done, previews=None: \
            asked.append((sorted(ids), side, done)) or True
        made, screen = self.open_mine()
        self.assertTrue(screen.rows[S_PLUS.id].tile.has_picture, "one in memory shows at once")
        (ids, side, done), = asked
        self.assertEqual((ids, side), (sorted([PRIMAL.id, ETERNAL.id]), 40), "the rest by id, off the UI thread")
        primal = screen.rows[PRIMAL.id].tile
        self.assertFalse(primal.has_picture)
        self.assertTrue(primal.placeholder.isVisibleTo(primal), "the puzzle until it arrives")
        done(PRIMAL.id, arrived)
        self.assertTrue(primal.has_picture)
        self.assertFalse(primal.placeholder.isVisibleTo(primal))
        self.assertFalse(screen.rows[ETERNAL.id].tile.has_picture, "a mod without a picture keeps its icon")
        self.assertEqual(primal.size(), screen.rows[ETERNAL.id].tile.size(), "nothing moves")

    def test_edit_then_save_makes_the_next_revision(self):
        made, screen = self.open_mine()
        screen.rows[PRIMAL.id].switch.setChecked(False)
        screen.rows[ETERNAL.id].up.click()
        screen.rows[S_PLUS.id].remove.click()
        self.assertTrue(screen.bar.isVisibleTo(self.view))
        self.assertEqual(screen.count.text(), "2 mods · 1 on")
        screen.save.click()
        stored = self.server.lists[made.id]
        self.assertEqual(stored["revision"], 2)
        self.assertEqual([(m["id"], m["enabled"]) for m in stored["mods"]], [(ETERNAL.id, True), (PRIMAL.id, False)])
        saves = [body for path, body in self.server.calls if path == "modlists/save"]
        self.assertEqual(saves[-1]["expectedRevision"], 1)
        self.assertFalse(screen.bar.isVisibleTo(self.view))
        self.assertEqual(self.toasts[-1], ("Changes saved", "Starter"))

    def test_discard_and_leaving_with_changes_asks_first(self):
        made, screen = self.open_mine()
        screen.rows[S_PLUS.id].remove.click()
        screen.discard.click()
        self.assertEqual(len(screen.draft), 3)
        screen.rows[S_PLUS.id].remove.click()
        self.answer = False
        self.assertFalse(self.view.back_one())
        self.assertIs(self.view.screen, screen)
        self.answer = True
        self.assertTrue(self.view.back_one())
        self.assertEqual(self.confirms[-1], ("Leave without saving?", "Leave"))
        self.assertEqual(len(self.server.lists[made.id]["mods"]), 3, "nothing was saved")

    def test_a_save_on_a_stale_revision_opens_the_conflict_and_never_saves_over(self):
        made, screen = self.open_mine()
        self.new_revision(made.id, (S_PLUS, SPYGLASS))   # saved on another PC meanwhile
        screen.rows[PRIMAL.id].remove.click()
        with mock.patch.object(mods_list.ConflictDialog, "exec", lambda dialog: self.dialogs.append(dialog)):
            screen.save.click()
        conflict = self.last(mods_list.ConflictDialog)
        self.assertEqual(conflict.heading.text(), "This list changed meanwhile")
        self.assertIn("A newer version was saved somewhere else", conflict.detail.text())
        self.assertEqual(self.server.lists[made.id]["revision"], 2, "the newer one stays")
        conflict.look()
        changed = self.last(mods_list.WhatChanged)
        self.assertEqual([(kind, entry.id) for kind, entry, _ in changed.lines],
                         [("added", ETERNAL.id), ("removed", SPYGLASS.id)])
        # Keep mine as a copy: a new list with the edit; the newer one is read again.
        conflict.choice = "copy"
        with mock.patch.object(mods_list.ConflictDialog, "exec", lambda dialog: setattr(dialog, "choice", "copy")):
            screen.conflict(2)
        copy = next(item for item in self.server.lists.values() if item["name"] == "Starter (my copy)")
        self.assertEqual([m["id"] for m in copy["mods"]], [S_PLUS.id, ETERNAL.id])
        self.assertEqual(copy["forkedFrom"], made.id)
        self.assertEqual([entry.id for entry in screen.draft], [S_PLUS.id, SPYGLASS.id])
        self.assertEqual(screen.full.revision, 2)

    def test_use_the_newer_one_drops_the_edit(self):
        made, screen = self.open_mine()
        self.new_revision(made.id, (SPYGLASS,))
        screen.rows[PRIMAL.id].remove.click()
        with mock.patch.object(mods_list.ConflictDialog, "exec", lambda dialog: setattr(dialog, "choice", "newer")):
            screen.save.click()
        self.assertEqual([entry.id for entry in screen.draft], [SPYGLASS.id])
        self.assertEqual(screen.full.revision, 2)
        self.assertFalse(screen.dirty())

    def test_a_new_list_is_saved_once_it_has_a_mod(self):
        self.view.show_tab("mine")
        with mock.patch.object(mods_page.NameDialog, "ask", return_value="Ragnarok weekend"):
            self.view.states["mine"].buttons["New list"].click()
        screen = self.view.screen
        self.assertEqual((screen.title.text(), screen.pill.text.text()), ("Ragnarok weekend", "Not saved yet"))
        self.assertFalse(screen.save.isEnabled())
        self.assertEqual(screen.state.title.text(), "No mods in this list yet")
        self.view.add_mod(WorkshopItem("731604991", "Structures Plus (S+)"))   # Browse's add goes to the open list
        self.assertEqual(screen.save.text(), "Save list")
        screen.save.click()
        stored, = self.server.lists.values()
        self.assertEqual((stored["name"], stored["revision"], len(stored["mods"])), ("Ragnarok weekend", 1, 1))
        self.assertEqual(screen.pill.text.text(), "Private")

    def test_add_mods_searches_the_workshop_inside_the_list(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        screen.add.click()
        self.assertTrue(screen.search.isVisibleTo(self.view))
        self.assertEqual(screen.add.text(), "Done adding")
        items = (WorkshopItem(S_PLUS.id, "Structures Plus (S+)"), WorkshopItem(PRIMAL.id, "Primal Fear"))
        screen.search.show_page(SearchPage("p", items, 2))
        first, second = screen.search.cards
        self.assertEqual((first.button.text(), first.button.isEnabled()), ("Added", False))
        second.button.click()
        self.assertEqual(second.button.text(), "Added")
        self.assertEqual([entry.id for entry in screen.draft], [S_PLUS.id, PRIMAL.id])

    def test_a_list_holds_at_most_200_mods(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        screen.draft = [ModEntry(str(10000 + index), f"Mod {index}") for index in range(200)]
        self.assertFalse(screen.add_mod(WorkshopItem(PRIMAL.id, "Primal Fear")))
        self.assertEqual(screen.note.text.text(), mods_list.FULL)

    def test_history_shows_versions_and_brings_an_earlier_one_back(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1)
        screen.load()
        screen.tool_buttons["History"].click()
        history = self.last(mods_list.HistoryDialog)
        self.assertEqual(sorted(key for key in history.buttons), [("look", 2), ("use", 1)])
        history.buttons[("look", 2)].click()
        self.assertEqual([(kind, entry.id) for kind, entry, _ in self.last(mods_list.WhatChanged).lines],
                         [("added", PRIMAL.id)])
        history.buttons[("use", 1)].click()
        stored = self.server.lists[made.id]
        self.assertEqual((stored["revision"], [m["id"] for m in stored["mods"]]), (3, [S_PLUS.id]))
        self.assertEqual(screen.full.revision, 3)
        self.assertEqual(self.confirms[-1], ("Go back to this version?", "Use this one"))

    def test_a_followed_list_is_read_only_with_save_a_copy(self):
        made, code = self.friends_list()
        self.api.follow(share_code=code)
        self.view.show_tab("following")
        self.cards("following")[0].more("Open")
        screen = self.view.screen
        self.assertEqual(screen.back.text(), "Following")
        self.assertEqual(list(screen.tool_buttons)[:3], ["Use in a world", "Save a copy", "Unfollow"])
        self.assertFalse(screen.add.isVisibleTo(self.view))
        self.assertFalse(any(row.switch.isVisibleTo(self.view) for row in screen.rows.values()))
        screen.tool_buttons["Save a copy"].click()
        self.assertTrue(any(item["name"] == "Bence’s Primal pack (copy)" and item["owner"] == "me"
                            for item in self.server.lists.values()))

    def test_part_bs_list_tools_hook_adds_its_button(self):
        def doctor(screen):
            control = QPushButton("Check with Mod Doctor")
            control.setAccessibleName("Check with Mod Doctor")
            return control
        with mock.patch.object(mods_page, "list_tools", lambda view: [doctor]):
            made, screen = self.open_mine()
        self.assertIn("Check with Mod Doctor", screen.tool_buttons)


class Sharing(Base):
    def share_dialog(self, made):
        self.view.show_tab("mine")
        self.cards("mine")[0].buttons["Share"].click()
        return self.last(mods_dialogs.ShareDialog)

    def test_share_shows_who_sees_it_and_the_code_as_boxes(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        dialog = self.share_dialog(made)
        self.assertEqual(dialog.heading.text(), "Share Starter")
        self.assertTrue(dialog.rows["private"].isChecked())
        self.assertFalse(dialog.code_card.isVisibleTo(dialog))
        dialog.rows["link"].click()
        code = self.server.lists[made.id]["shareCode"]
        self.assertEqual(self.server.lists[made.id]["visibility"], "link")
        self.assertTrue(dialog.code_card.isVisibleTo(dialog))
        self.assertEqual(dialog.field.chars(), code)
        dialog.copy.click()
        self.assertEqual(QApplication.clipboard().text(), code)
        self.assertEqual(self.toasts[-1][0], "Code copied")
        dialog.rows["friends"].click()
        self.assertEqual(self.server.lists[made.id]["visibility"], "friends")
        self.assertEqual(dialog.field.chars(), code, "the same code")

    def test_a_new_code_and_making_it_private_ask_first(self):
        made = self.api.save(name="Starter", mods=[S_PLUS], visibility="link")
        old = self.server.lists[made.id]["shareCode"]
        dialog = self.share_dialog(made)
        self.assertEqual(dialog.field.chars(), old)
        self.answer = False
        dialog.new_code.click()
        self.assertEqual(self.server.lists[made.id]["shareCode"], old)
        self.answer = True
        dialog.new_code.click()
        self.assertNotEqual(self.server.lists[made.id]["shareCode"], old)
        self.assertEqual(dialog.field.chars(), self.server.lists[made.id]["shareCode"])
        self.assertEqual(self.confirms[-1], ("Make a new code?", "New code"))
        self.answer = False
        dialog.rows["private"].click()
        self.assertEqual(self.server.lists[made.id]["visibility"], "link")
        self.assertTrue(dialog.rows["link"].isChecked(), "the choice goes back")
        self.answer = True
        dialog.rows["private"].click()
        self.assertEqual(self.server.lists[made.id]["visibility"], "private")
        self.assertEqual(self.confirms[-1], ("Make it private?", "Make private"))

    def test_a_public_list_can_only_leave_community_first(self):
        made = self.api.save(name="Starter", mods=[S_PLUS], visibility="link")
        self.api.publish(made.id)
        dialog = self.share_dialog(made)
        self.assertTrue(dialog.public.isVisibleTo(dialog))
        self.assertFalse(any(row.isEnabled() for row in dialog.rows.values()))

    def test_enter_a_code_previews_then_follows_and_following_never_touches_a_world(self):
        made, code = self.friends_list()
        dialog = mods_dialogs.CodeDialog(self.view, self.view.model, self.view.toast)
        dialog.field.setText(code[:5].lower() + " " + code[5:])
        self.assertEqual(dialog.field.chars(), code)
        self.assertTrue(dialog.result.isVisibleTo(dialog))
        self.assertEqual(dialog.result_name.text(), "Bence’s Primal pack")
        self.assertEqual(dialog.result_line.text(), "Mod list by Bence · 2 mods · saved 21\u00a0Dec")
        dialog.follow.click()
        self.assertEqual(self.toasts[-1], ("Following", "Bence’s Primal pack"))
        self.assertNotIn("worlds/modlist", [path for path, _ in self.server.calls])
        self.view.show_tab("following")
        card, = self.cards("following")
        self.assertEqual(card.badge.text.text(), "Up to date")
        self.assertEqual(self.view.tabs.tabs["following"].text(), "Following · 1")

    def test_a_wrong_code_and_too_many_tries_say_so_under_the_boxes(self):
        dialog = mods_dialogs.CodeDialog(self.view, self.view.model, self.view.toast)
        dialog.field.setText("K7M2XQ4P9B")
        self.assertEqual(dialog.field.tone, "error")
        self.assertEqual(dialog.note.text.text(), mods_dialogs.CODE_WORDS["not_found"][0])
        self.assertFalse(dialog.result.isVisibleTo(dialog))
        self.server.fail["modlists/get"] = (429, {"error": "rate_limited", "retryAfterSec": 600})
        dialog.field.setText("K7M2XQ4P9C")
        self.assertEqual((dialog.field.tone, dialog.note.text.text()),
                         ("warning", "Too many tries. Try again in 10 minutes."))
        dialog.field.setText("K7M2X")
        self.assertEqual(dialog.field.tone, None)
        self.assertFalse(dialog.note.isVisibleTo(dialog))

    def test_your_own_code_cant_be_followed(self):
        made = self.api.save(name="Starter", mods=[S_PLUS], visibility="link")
        dialog = mods_dialogs.CodeDialog(self.view, self.view.model, self.view.toast)
        dialog.field.setText(self.server.lists[made.id]["shareCode"])
        self.assertFalse(dialog.follow.isEnabled())
        self.assertTrue(dialog.copy.isEnabled())
        self.assertEqual(dialog.note.text.text(), "This is your own list.")


class Following(Base):
    def test_a_new_version_shows_a_dot_and_what_changed_lists_it_then_marks_it_seen(self):
        made, code = self.friends_list(mods=(S_PLUS, PRIMAL, ETERNAL, SPYGLASS))
        self.api.follow(share_code=code)
        self.new_revision(made.id, (ETERNAL, S_PLUS, PRIMAL, ModEntry("1609138312", "Dino Storage v2")))
        self.view.show_tab("following")
        following = self.view.tabs.tabs["following"]
        self.assertEqual(following.text(), "Following · 1")   # 22 Dec: the app's red dot, not a "•" letter
        self.assertFalse(following.dot.isHidden(), "the changed list's dot shows")
        self.assertEqual(following.accessibleName(), "Following · 1, 1 changed")
        card, = self.cards("following")
        self.assertEqual(card.badge.text.text(), "New version")
        self.assertEqual(card.line.text(), "Mod list by Bence · 4 mods · saved 21\u00a0Dec · a newer version is available")
        self.assertEqual(list(card.buttons), ["See what changed", "Save a copy", "Use in a world", "Check", "More"])
        card.buttons["See what changed"].click()
        dialog = self.last(mods_list.WhatChanged)
        self.assertTrue(dialog.detail.isHidden(), "no version numbers")
        self.assertEqual([(kind, entry.id, words) for kind, entry, words in dialog.lines],
                         [("moved", ETERNAL.id, "Moved from 3rd to 1st"), ("added", "1609138312", "Added"),
                          ("removed", SPYGLASS.id, "Removed")])
        dialog.done(0)
        self.assertEqual(self.view.tabs.tabs["following"].text(), "Following · 1")
        self.assertEqual(self.cards("following")[0].badge.text.text(), "Up to date")

    def test_a_list_made_private_again_says_no_longer_shared(self):
        made, code = self.friends_list()
        self.api.follow(share_code=code)
        self.server.lists[made.id]["visibility"] = "private"
        self.view.show_tab("following")
        card, = self.cards("following")
        self.assertEqual(card.badge.text.text(), "No longer shared")
        self.assertIn("the last version you saw stays here", card.line.text())
        self.assertNotIn("Use in a world", card.buttons)

    def test_unfollow_asks_first(self):
        made, code = self.friends_list()
        self.api.follow(share_code=code)
        self.view.show_tab("following")
        self.cards("following")[0].more("Unfollow")
        self.assertEqual(self.confirms[-1], ("Unfollow Bence’s Primal pack?", "Unfollow"))
        self.assertEqual(self.view.states["following"].title.text(), "Not following anything yet")

    def test_changes_between_versions(self):
        a, b, c, d = (ModEntry(str(10000 + n), f"Mod {n}") for n in range(4))
        found = mods_parts.changes((a, b, c, d), (d, a, ModEntry(b.id, b.label, False), ModEntry("20000", "")))
        self.assertEqual([(kind, entry.id, words) for kind, entry, words in found],
                         [("moved", d.id, "Moved from 4th to 1st"), ("off", b.id, "Turned off"),
                          ("added", "20000", "Added"), ("removed", c.id, "Removed")])
        self.assertEqual(mods_parts.changes((a, b), (a, b)), [])
        self.assertEqual(mods_parts.mod_name(ModEntry("20000", "")), "Workshop item 20000")


class UseInAWorld(Base):
    def test_it_says_what_changes_and_when_then_sets_the_worlds_mods_and_links_it(self):
        made = self.api.save(name="Starter", mods=[S_PLUS, PRIMAL])
        self.view.show_tab("mine")
        self.cards("mine")[0].buttons["Use in a world"].click()
        dialog = self.last(mods_dialogs.UseInWorld)
        self.assertEqual(dialog.confirm_button.text(), "Use in Primal Sunday")   # the only world: chosen
        self.assertIn("Primal Sunday’s mods become this list’s 2 mods", dialog.what_line.text.text())
        self.assertIn("next start", dialog.when_line.text.text())
        self.assertEqual(self.site.calls, [], "nothing changes before Use")
        dialog.sync_rows["pinned"].click()
        dialog.confirm_button.click()
        self.assertEqual([path for path, _ in self.site.calls], ["worlds/get", "worlds/update"])
        self.assertEqual(self.site.calls[1][1], {"worldId": WORLD, "expectedRevision": 4, "mods": [
            {"id": S_PLUS.id, "label": S_PLUS.label, "enabled": True},
            {"id": PRIMAL.id, "label": PRIMAL.label, "enabled": True}]})
        self.assertEqual(self.server.worlds[WORLD], {"modlistId": made.id, "modlistRevision": 1,
                                                     "modlistSync": "pinned"})
        self.assertEqual(self.toasts[-1][0], "Mods set")

    def test_a_world_changed_meanwhile_is_read_again_once(self):
        made = self.api.save(name="Starter", mods=[S_PLUS])
        full = self.api.get(made.id)
        self.site.stale = 1
        done, failed = [], []
        self.view.model.use_in_world(WORLD, full, "follow", done.append, failed.append)
        self.assertEqual(len(done), 1)
        self.assertEqual([path for path, _ in self.site.calls], ["worlds/get", "worlds/update"] * 2)
        self.site.stale = 2
        self.view.model.use_in_world(WORLD, full, "follow", done.append, failed.append)
        self.assertEqual(failed, [mods_page.WORLD_CHANGED])

    def test_without_a_world_it_says_how_to_get_one(self):
        self.view.model._worlds = lambda: []
        made = self.api.save(name="Starter", mods=[S_PLUS])
        self.view.use_in_world(self.api.get(made.id))
        dialog = self.last(mods_dialogs.UseInWorld)
        self.assertIn(mods_dialogs.NO_WORLDS, self.texts(dialog))
        self.assertTrue(dialog.confirm_button.isHidden())

    def test_worlds_come_from_the_worlds_page_owner_only(self):
        web = SimpleNamespace(worlds=[{"worldId": WORLD.upper(), "name": "Mine", "role": "owner"},
                                      {"worldId": "11111111-2222-4333-8444-555555555555", "name": "Theirs",
                                       "role": "member"}])
        ctx = SimpleNamespace(window=SimpleNamespace(views=[None, SimpleNamespace(web=web)]))
        self.assertEqual(mods_page.ModsModel(ctx).worlds(), [(WORLD, "Mine")])
        self.assertEqual(mods_page.ModsModel(SimpleNamespace()).worlds(), [])


class Screenshots(Base):
    @unittest.skipUnless(os.environ.get("MODS_SHOTS"), "screenshots on request")
    def test_screenshots(self):
        folder = os.environ["MODS_SHOTS"]
        size = tuple(int(n) for n in os.environ.get("MODS_SIZE", "1180x900").split("x"))
        tag = os.environ.get("MODS_TAG", "")
        made, code = self.friends_list(mods=(PRIMAL, S_PLUS, ETERNAL, SPYGLASS))
        self.api.follow(share_code=code)
        self.new_revision(made.id, (ETERNAL, PRIMAL, S_PLUS, ModEntry("1609138312", "Dino Storage v2")))
        mine = self.api.save(name="Ragnarok Primal Fear", mods=[PRIMAL, ETERNAL, S_PLUS, SPYGLASS], visibility="link")
        self.api.save(name="Building pack", mods=[S_PLUS])
        self.view.resize(*size)
        self.view.show()

        def shot(name, widget=None):
            for _ in range(3):
                APP.processEvents()
            (widget or self.view).grab().save(os.path.join(folder, f"{name}{tag}.png"))

        for tab in ("browse", "mine", "following", "community"):
            self.view.show_tab(tab)
            self.view.tabs.select(tab, animate=False)
            shot(f"tab-{tab}")
        self.view.show_tab("browse")
        self.view.search.field.setText("primal")
        self.view.search.timer.stop()
        self.view.search.show_page(SearchPage("primal", (
            WorkshopItem(PRIMAL.id, PRIMAL.label, "Pikkon38", 1_400_000, 2900 * 1024**2, 1766275200),
            WorkshopItem(ETERNAL.id, ETERNAL.label, "Eternal team", 310_000, 380 * 1024**2, 1765497600),
            WorkshopItem(S_PLUS.id, S_PLUS.label, "Orionsun", 1_200_000, 50 * 1024**2, 1764633600)), 3))
        shot("tab-browse-results")
        self.view.show_tab("mine")
        next(card for card in self.cards("mine") if card.item.id == mine.id).more("Open")
        self.view.screen.rows[S_PLUS.id].switch.setChecked(False)
        shot("list")
        dialogs = []
        self.view.screen.tool_buttons["Share"].click()
        dialogs.append(("share", self.last(mods_dialogs.ShareDialog)))
        self.view.screen.tool_buttons["Use in a world"].click()
        dialogs.append(("use-in-world", self.last(mods_dialogs.UseInWorld)))
        self.view.screen.tool_buttons["History"].click()
        dialogs.append(("history", self.last(mods_list.HistoryDialog)))
        self.answer = True
        self.view.screen.discard.click()
        self.view.back_one()
        self.view.show_tab("following")
        self.cards("following")[0].buttons["See what changed"].click()
        dialogs.append(("what-changed", self.last(mods_list.WhatChanged)))
        code_dialog = mods_dialogs.CodeDialog(self.view, self.view.model, self.view.toast, use_in_world=lambda i: None)
        code_dialog.field.setText(code)
        dialogs.append(("enter-code", code_dialog))
        wrong = mods_dialogs.CodeDialog(self.view, self.view.model, self.view.toast)
        wrong.field.setText("K7M2XQ4P9B")
        dialogs.append(("enter-code-wrong", wrong))
        detail = mods_dialogs.ModDetail(self.view, WorkshopItem(S_PLUS.id, S_PLUS.label, "Orionsun", 1_200_000,
                                                                 50 * 1024**2, 1764633600), self.pictures, ["x"],
                                        on_add=lambda item: None)
        dialogs.append(("mod-detail", detail))
        screen = mods_list.ListScreen(self.view, self.view.model.lists["mine"].lists[0])
        conflict = mods_list.ConflictDialog(self.view, screen, 5)
        dialogs.append(("conflict", conflict))
        for name, dialog in dialogs:
            dialog.show()
            dialog.fit()
            shot(f"dialog-{name}", dialog)
            dialog.hide()
        self.server.offline = True
        self.view.model.lists["following"] = None
        self.view.model.load("following")
        shot("state-offline")
        self.features.live = False
        self.view.show_tab("mine")
        shot("state-not-live")


class WritesInOrder(Base):
    """Every Mods action runs, one at a time, in the order asked, each with its own answer (read_later merged
    them: three quick Adds saved two, and with no list two "My mods" lists)."""

    def test_three_quick_adds_all_land_in_one_new_list(self):
        import threading
        import time
        from sharever_connect import background

        release = threading.Event()
        server = self.server

        class SlowSave(mods_api.ModsApi):
            def save(self, *args, **kwargs):
                release.wait(5)
                return super().save(*args, **kwargs)

        model = mods_page.ModsModel(self.ctx, api=SlowSave(server.post))
        answers = []
        mods = [WorkshopItem(S_PLUS.id, S_PLUS.label), WorkshopItem(PRIMAL.id, PRIMAL.label),
                WorkshopItem(ETERNAL.id, ETERNAL.label)]
        with mock.patch.object(mods_page, "read_later", background.read_later):
            for mod in mods:
                self.assertTrue(model.add_mod(None, mod, then=lambda m=mod: answers.append(m.id)))
            APP.processEvents()
            self.assertEqual(answers, [])
            release.set()
            deadline = time.monotonic() + 10
            while len(answers) < 3 and time.monotonic() < deadline:
                APP.processEvents()
                time.sleep(0.01)
        self.assertEqual(answers, [S_PLUS.id, PRIMAL.id, ETERNAL.id], "each Add answers once, in order")
        made, = server.lists.values()
        self.assertEqual(made["name"], "My mods")
        self.assertEqual([m["id"] for m in made["mods"]], [S_PLUS.id, PRIMAL.id, ETERNAL.id])

    def test_actions_on_different_lists_each_get_their_answer(self):
        held = []
        one = self.api.save(name="One", mods=[S_PLUS])
        two = self.api.save(name="Two", mods=[S_PLUS])
        model = self.view.model
        got = []
        with mock.patch.object(mods_page, "read_later", lambda owner, key, work, done: held.append((work, done))):
            model.get(one.id, lambda full: got.append(full.name))
            model.get(two.id, lambda full: got.append(full.name))
            self.assertEqual(len(held), 1, "the second waits its turn")
            work, done = held.pop(0)
            done(work())
            work, done = held.pop(0)
            done(work())
        self.assertEqual(got, ["One", "Two"])

    def test_a_failing_action_does_not_hold_up_the_next(self):
        model = self.view.model
        got = []
        model.act("boom", lambda api: 1 / 0, lambda _r: got.append("boom"))
        model.act("next", lambda api: "fine", got.append)
        self.assertEqual(got, ["fine"])

    def test_an_add_after_its_new_list_was_deleted_starts_a_new_one(self):
        model = self.view.model
        model.add_mod(None, WorkshopItem(S_PLUS.id, S_PLUS.label))
        first, = self.server.lists
        self.api.delete(first)
        model.add_mod(None, WorkshopItem(PRIMAL.id, PRIMAL.label))
        second, = self.server.lists
        self.assertNotEqual(first, second)
        self.assertEqual([m["id"] for m in self.server.lists[second]["mods"]], [PRIMAL.id])


class Robustness(Base):
    """22 Dec robustness review: a failure of any kind still ends the loading state, and opening the Mods page
    doesn't ask for every followed list one by one."""

    def test_a_crash_in_a_tab_read_still_ends_its_loading(self):
        model = self.view.model
        with mock.patch.object(model.api, "lists", side_effect=RuntimeError("odd")):
            model.load("mine")
        self.assertEqual(model.loading, set(), "the spinner stops")
        self.assertIn("mine", model.errors)

    def test_an_action_that_crashes_still_answers_its_caller(self):
        model = self.view.model
        errors, got = [], []
        model.act("boom", lambda api: {}["missing"], got.append, on_error=errors.append)
        self.assertEqual(got, [])
        self.assertEqual([error.code for error in errors], ["server_error"])

    def follow_many(self, count):
        made = []
        for n in range(count):
            item, code = self.friends_list(name=f"List {n:02d}")
            self.api.follow(share_code=code)
            made.append(item)
        model = self.view.model
        for item in made:   # read once: this PC keeps each followed list
            model.cache.remember(self.api.get(item.id))
        return made

    def gets(self):
        return [body for path, body in self.server.calls if path == "modlists/get"]

    def test_lists_on_later_pages_of_following_are_not_asked_for(self):
        made = self.follow_many(30)   # 24 on page 1, the rest on page 2
        del self.server.calls[:]
        self.view.model.load("following")
        self.assertEqual(self.gets(), [], "nextPage is read before a list counts as missing")
        self.assertEqual(self.view.model.gone, set())
        self.assertEqual([body.get("page") for path, body in self.server.calls if path == "modlists/list"], [1, 2])
        self.assertEqual(len(made), 30)

    def test_a_list_known_gone_is_asked_about_at_most_once_an_hour(self):
        made = self.follow_many(2)
        self.server.user = "friend"
        mods_api.ModsApi(self.server.post).delete(made[0].id)
        self.server.user = "me"
        model = self.view.model
        model.load("following")
        self.assertEqual(model.gone, {made[0].id})
        del self.server.calls[:]
        model.load("following")
        self.assertEqual(self.gets(), [], "known gone: not asked again so soon")
        self.assertEqual(model.gone, {made[0].id}, "and still shown as gone")
        later = mods_page.time.monotonic() + model.GONE_RECHECK_S + 1
        with mock.patch.object(mods_page.time, "monotonic", return_value=later):
            model.load("following")
        self.assertEqual([body["id"] for body in self.gets()], [made[0].id], "an hour later: asked once more")

    def test_page_one_shows_before_the_gone_check(self):
        self.follow_many(1)
        self.server.follows.clear()
        del self.server.calls[:]
        held = []
        with mock.patch.object(mods_page, "read_later", lambda owner, key, work, done: held.append((key, work, done))):
            self.view.model.load("following")
            key, work, done = held.pop(0)
            done(work())
            self.assertIsNotNone(self.view.model.lists["following"], "page 1 is shown at once")
            self.assertNotIn("following", self.view.model.loading)
            self.assertEqual(self.gets(), [], "nothing asked yet")
            key, work, done = held.pop(0)
        self.assertEqual(key, "followed gone")
        done(work())
        self.assertEqual(len(self.gets()), 1, "the gone check is its own later read")


if __name__ == "__main__":
    unittest.main()
