"""The Mods page against boards M03, M04, M05/M06 and M09 (their last gaps): sizes, followers and "used in" on My
lists, Import, the profiles row; a list's Publish and Check list, its info strip (the world that uses it, this PC,
Steam), sizes and "Newer on Steam" on rows, drag to reorder, its description; Share's Community row, History's
summaries; What changed's who and when, sizes and its world box with Apply. Against the local fake of sharever.app;
nothing reaches the network and dialogs never block."""

import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QLabel

from sharever_connect import mod_sync, mods_api
from sharever_connect.client_mods import MISSING, READY, UPDATE, ModInfo, ModState
from sharever_connect.components import Dialog
from sharever_connect.mods_api import ModEntry, ModsError, Settings
from sharever_connect.views import mods_community, mods_dialogs, mods_kinds, mods_list, mods_page, mods_parts
from tests.fake_mods_server import FakeModsServer
from tests.test_mods_page import APP, ETERNAL, PRIMAL, S_PLUS, SPYGLASS, WORLD, Base, now

del APP   # made by test_mods_page
REAL_CONFIRM = mods_dialogs.confirm   # the tests' Base replaces it with a fake

GB = 1024 ** 3
MB = 1024 ** 2


class FakeEngine:
    """ClientMods.states as this PC would answer: READY unless told otherwise."""

    def __init__(self, states=None):
        self.states_by_id = dict(states or {})
        self.asked = []

    def states(self, numbers, details):
        self.asked.append(tuple(numbers))
        return [ModState(number, (details.get(number) or ModInfo(number)).title,
                         (details.get(number) or ModInfo(number)).size, self.states_by_id.get(number, READY))
                for number in numbers]


class Provider:
    """The Workshop search's lookup and collection, as tests want them."""

    def __init__(self, names=None, collections=None):
        self.names = dict(names or {})
        self.collections = dict(collections or {})
        self.asked = []

    def lookup(self, ids):
        self.asked.append(("lookup", tuple(ids)))
        return {mod_id: self.names[mod_id] for mod_id in ids if mod_id in self.names}

    def collection(self, collection_id):
        self.asked.append(("collection", collection_id))
        return self.collections.get(collection_id)


class Boards(Base):
    def setUp(self):
        super().setUp()
        for target in (mods_list, mods_dialogs, mods_community):
            patcher = mock.patch.object(target, "read_later", now)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.engine = FakeEngine()
        self.client = SimpleNamespace(details={}, fetch=lambda ids: {}, engine=self.engine, names={},
                                      sync=SimpleNamespace(hosts={}))
        self.ctx.client_mods = self.client

    def open_mine(self, name="Starter", mods=(S_PLUS, PRIMAL), **extra):
        made = self.api.save(name=name, mods=list(mods), **extra)
        self.view.show_tab("mine")
        card = next(card for card in self.cards("mine") if card.item.id == made.id)
        card.more("Open")
        return made, self.view.screen

    def link(self, made, revision=1, sync="follow"):
        self.view.model.remember_link(WORLD, made.id, revision=revision, sync=sync)


# M03 My lists -----------------------------------------------------------------------------------------------------
class ListSizes(unittest.TestCase):
    def doc(self, **extra):
        return {"id": "0b6a9a1e-3c3f-4a55-9d3e-7d3c1b2a4f11", "kind": "mods", "name": "Pack", "revision": 1,
                "visibility": "private", **extra}

    def test_size_bytes_is_read_tolerantly(self):
        read = mods_api.ListSummary.read
        self.assertEqual(read(self.doc(sizeBytes=6_764_573_491)).size_bytes, 6_764_573_491)
        self.assertEqual(read(self.doc(sizeBytes=0)).size_bytes, 0)
        for odd in (None, -5, "12", 1.5, True):
            self.assertIsNone(read(self.doc(sizeBytes=odd)).size_bytes, odd)
        self.assertIsNone(read(self.doc()).size_bytes, "absent on an older server")

    def test_get_and_revision_read_size_bytes_tolerantly_too(self):
        read = mods_api.ModList.read
        self.assertEqual(read(self.doc(sizeBytes=6_764_573_491)).size_bytes, 6_764_573_491)
        self.assertEqual(read(self.doc(sizeBytes=0)).size_bytes, 0)
        for odd in (None, -5, "12", 1.5, True):
            self.assertIsNone(read(self.doc(sizeBytes=odd)).size_bytes, odd)
        self.assertIsNone(read(self.doc()).size_bytes, "absent until sharever.app's next Publish")

    def test_the_card_line_shows_a_size_only_above_zero(self):
        item = mods_api.ListSummary.read(self.doc(sizeBytes=int(6.3 * GB), mine=True, modCount=11, followers=4))
        self.assertEqual(mods_parts.list_line(item), "Mod list · 11 mods · 6.3 GB · 4 followers")
        none = mods_api.ListSummary.read(self.doc(sizeBytes=0, mine=True, modCount=11))
        self.assertEqual(mods_parts.list_line(none), "Mod list · 11 mods")

    def test_a_wrapped_card_line_never_starts_a_line_with_a_separator(self):
        """22 Dec (shot 04, after the first fix): the wrapped line started with "· revision 3". The dot is drawn
        only between two facts on one line: at a wrap there is none, at either end."""
        words = "Mod list · 5 mods · 3.3 GB · 4 followers · used in Ragnarok Trio · revision 3"
        line = mods_parts.FactsLine(words)
        self.addCleanup(line.deleteLater)
        line.show()
        for width in range(80, 620, 7):
            line.resize(width, line.heightForWidth(width))
            QApplication.processEvents()
            shown = QLabel.text(line).split("\n")
            self.assertEqual(" · ".join(part.replace(" ·\u00a0", " · ") for part in shown), words, width)
            for part in shown:
                self.assertFalse(part.startswith("·") or part.rstrip().endswith("·"), f"{width} px: {shown}")
                if " ·" in part:   # two facts or more: they fit side by side
                    self.assertLessEqual(line.fontMetrics().horizontalAdvance(part), line.contentsRect().width(),
                                         f"{width} px: {shown}")
            self.assertEqual(line.heightForWidth(width), line.height())
            self.assertGreaterEqual(line.height(), line.fontMetrics().lineSpacing() * len(shown))
        self.assertEqual(line.text(), words)

    def test_a_wrapped_card_line_never_ends_a_line_on_a_separator(self):
        """22 Dec (shot 04): "...used in Ragnarok Trio ·" broke before "revision 3", leaving the dot at the end of a
        line. A separator stays with the item after it, at any width; the words read the same."""
        from PySide6.QtGui import QTextLayout, QTextOption
        words = "Mod list · 5 mods · 3.3 GB · 4 followers · used in Ragnarok Trio · revision 3"
        line = mods_parts.FactsLine(words)
        self.addCleanup(line.deleteLater)
        line.ensurePolished()
        self.assertEqual(line.text(), words)
        self.assertTrue(line.wordWrap())
        shown = line.shown_text()
        for width in range(60, 520):
            layout = QTextLayout(shown, line.font())
            option = QTextOption()
            option.setWrapMode(QTextOption.WrapMode.WordWrap)
            layout.setTextOption(option)
            layout.beginLayout()
            ends = []
            while True:
                text_line = layout.createLine()
                if not text_line.isValid():
                    break
                text_line.setLineWidth(width)
                ends.append(shown[text_line.textStart():text_line.textStart() + text_line.textLength()].rstrip())
            layout.endLayout()
            self.assertFalse(any(end.endswith("·") for end in ends), f"{width} px: {ends}")

    def test_used_words(self):
        self.assertEqual(mods_parts.used_words([("w", "Ragnarok Trio", 6, "follow")]), "used in Ragnarok Trio")
        self.assertEqual(mods_parts.used_words([("w", None, 6, "follow")]), "used in 1 world")
        self.assertEqual(mods_parts.used_words([("a", "A", 1, None), ("b", "B", 1, None)]), "used in 2 worlds")
        self.assertEqual(mods_parts.used_words([]), "")


class MyListsBoard(Boards):
    def test_cards_show_size_followers_and_the_world_that_uses_them_without_asking_more(self):
        made = self.api.save(name="Ragnarok Primal Fear", mods=[S_PLUS, PRIMAL], visibility="link")
        self.server.sizes[made.id] = int(6.3 * GB)
        self.server.follows[("friend", made.id)] = 1
        self.link(made)
        self.view.show_tab("mine")
        card, = self.cards("mine")
        self.assertEqual(card.line.text(),
                         "Mod list · 2 mods · 6.3 GB · 1 follower · used in Primal Sunday · saved 21\u00a0Dec")
        calls = len(self.server.calls)
        self.view.render()
        self.view.render_scope("mine")
        self.assertEqual(self.server.calls[calls:], [], "a card asks sharever.app nothing")

    def test_worlds_from_the_hosts_reports_count_too(self):
        made = self.api.save(name="Pack", mods=[S_PLUS])
        other = "1b6a9a1e-3c3f-4a55-9d3e-7d3c1b2a4f10"
        for world_id in (WORLD, other):
            self.client.sync.hosts[world_id] = SimpleNamespace(link=mods_api.WorldLink(made.id, 1, "follow"))
        self.view.show_tab("mine")
        self.assertIn("used in 2 worlds", self.cards("mine")[0].line.text())
        self.view.model.remember_link(other, None)   # relinked from here to no list
        self.view.model.changed.emit()
        self.assertIn("used in Primal Sunday", self.cards("mine")[0].line.text())

    def test_profiles_sit_behind_their_row_when_there_are_mod_lists(self):
        self.api.save(name="Pack", mods=[S_PLUS])
        self.api.save(name="Rates", kind="settings", settings=Settings(ini="[ServerSettings]\nXPMultiplier=2\n"))
        self.api.save(name="Whole", kind="world", mods=[S_PLUS], settings=Settings(ini="", map_id="TheIsland"))
        self.view.show_tab("mine")
        row = self.view.profiles_row
        self.assertTrue(row.isVisibleTo(self.view))
        self.assertEqual(row.title.text(), "Settings and world profiles")
        self.assertEqual(row.line.text(), "2 profiles. They are shared and followed the same way.")
        self.assertEqual([card.item.name for card in self.cards("mine")], ["Pack"])
        row.button.click()
        self.assertEqual(sorted(card.item.name for card in self.cards("mine")), ["Pack", "Rates", "Whole"])
        self.assertEqual(row.button.text(), "Hide")
        row.button.click()
        self.assertEqual([card.item.name for card in self.cards("mine")], ["Pack"])

    def test_profiles_alone_show_without_the_row(self):
        self.api.save(name="Rates", kind="settings", settings=Settings(ini="[ServerSettings]\nXPMultiplier=2\n"))
        self.view.show_tab("mine")
        self.assertFalse(self.view.profiles_row.isVisibleTo(self.view))
        self.assertEqual([card.item.name for card in self.cards("mine")], ["Rates"])

    def test_import_has_its_button_beside_new_list(self):
        self.view.show_tab("mine")
        self.assertTrue(self.view.import_list.isVisibleTo(self.view))
        self.assertEqual(self.view.import_list.text(), "Import")
        self.features.live = False
        self.view.render()
        self.assertFalse(self.view.import_list.isVisibleTo(self.view))


class Import(Boards):
    def dialog(self, provider=None, **extra):
        opened = []
        dialog = mods_dialogs.ImportDialog(self.view, self.view.model, self.view.toast, opened=opened.append,
                                           provider=provider, **extra)
        return dialog, opened

    def test_workshop_ids_and_links_become_a_private_list_with_their_names(self):
        provider = Provider({S_PLUS.id: "Structures Plus (S+)", PRIMAL.id: "Primal Fear"})
        dialog, opened = self.dialog(provider)
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.text.setPlainText(f"https://steamcommunity.com/sharedfiles/filedetails/?id={S_PLUS.id}\n{PRIMAL.id}")
        dialog.name.setText("Weekend")
        dialog.confirm_button.click()
        made, = opened
        stored = self.server.lists[made.id]
        self.assertEqual((stored["name"], stored["visibility"], [(m["id"], m["label"]) for m in stored["mods"]]),
                         ("Weekend", "private", [(S_PLUS.id, "Structures Plus (S+)"), (PRIMAL.id, "Primal Fear")]))
        self.assertEqual(self.toasts[-1][0], "Imported")

    def test_a_steam_collection_reads_its_mods_in_order(self):
        provider = Provider({PRIMAL.id: "Primal Fear"}, {"1234567": [PRIMAL.id, S_PLUS.id]})
        dialog, opened = self.dialog(provider)
        dialog.rows["collection"].click()
        dialog.text.setPlainText("https://steamcommunity.com/sharedfiles/filedetails/?id=1234567")
        dialog.confirm_button.click()
        made, = opened
        self.assertEqual([entry.id for entry in made.mods], [PRIMAL.id, S_PLUS.id])
        self.assertEqual(made.name, "Steam Collection")
        self.assertIn(("collection", "1234567"), provider.asked)

    def test_a_collection_that_cant_be_read_says_so_and_saves_nothing(self):
        dialog, opened = self.dialog(Provider())
        dialog.rows["collection"].click()
        dialog.text.setPlainText("1234567")
        dialog.confirm_button.click()
        self.assertEqual(dialog.status.text.text(), mods_dialogs.IMPORT_WORDS["no_collection"])
        self.assertEqual(opened, [])
        self.assertNotIn("modlists/save", [path for path, _ in self.server.calls])
        no_route = SimpleNamespace(lookup=lambda ids: {})   # the keyless page has no collections
        dialog, opened = self.dialog(no_route)
        dialog.rows["collection"].click()
        dialog.text.setPlainText("1234567")
        dialog.confirm_button.click()
        self.assertEqual(dialog.status.text.text(), mods_dialogs.IMPORT_WORDS["no_collections"])
        empty = Provider(collections={"1234567": []})
        dialog, opened = self.dialog(empty)
        dialog.rows["collection"].click()
        dialog.text.setPlainText("1234567")
        dialog.confirm_button.click()
        self.assertEqual(dialog.status.text.text(), mods_dialogs.IMPORT_WORDS["empty_collection"])

    def test_text_without_ids_says_so(self):
        dialog, opened = self.dialog(Provider())
        dialog.text.setPlainText("just words")
        dialog.confirm_button.click()
        self.assertEqual(dialog.status.text.text(), mods_dialogs.IMPORT_WORDS["no_ids"])
        self.assertTrue(dialog.confirm_button.isEnabled(), "fix it and try again")

    def test_a_sharever_world_file_keeps_its_kind_and_settings(self):
        from sharever_connect import ark_profiles
        profile = ark_profiles.Profile(kind="world", name="Whole island", map_id="TheIsland",
                                       mods=((S_PLUS.id, S_PLUS.label, True),),
                                       other=(("GameUserSettings.ini", "ServerSettings", "XPMultiplier", "2.0"),))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "island.sharever.world"
            path.write_text(json.dumps(ark_profiles.export(profile)), encoding="utf-8")
            dialog, opened = self.dialog(Provider(), choose_file=lambda parent: str(path))
            dialog.rows["file"].click()
            self.assertFalse(dialog.confirm_button.isEnabled())
            dialog.file_button.click()
            self.assertEqual(dialog.file_name.text(), "island.sharever.world")
            dialog.confirm_button.click()
        made, = opened
        self.assertEqual((made.kind, made.name, [entry.id for entry in made.mods], made.settings.map_id),
                         ("world", "Whole island", [S_PLUS.id], "TheIsland"))

    def test_a_password_in_a_file_never_leaves_the_pc(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "GameUserSettings.ini"
            path.write_text("[ServerSettings]\nXPMultiplier=2.0\nServerAdminPassword=hunter2\n", encoding="utf-8")
            dialog, opened = self.dialog(Provider(), choose_file=lambda parent: str(path))
            dialog.rows["file"].click()
            dialog.file_button.click()
            dialog.confirm_button.click()
        made, = opened
        self.assertIn("XPMultiplier=2.0", made.settings.ini)
        self.assertNotIn("hunter2", json.dumps([body for _path, body in self.server.calls]))

    def test_a_file_connect_cant_read_says_so(self):
        dialog, opened = self.dialog(Provider(), choose_file=lambda parent: "C:/nowhere/missing.sharever.world")
        dialog.rows["file"].click()
        dialog.file_button.click()
        dialog.confirm_button.click()
        self.assertEqual((opened, dialog.status.text.text()), ([], "Connect couldn’t read that file."))

    def test_the_page_opens_the_imported_list(self):
        provider = Provider({S_PLUS.id: "Structures Plus (S+)"})
        made = []
        real = mods_dialogs.ImportDialog

        def make(*args, **kwargs):
            dialog = real(*args, provider=provider, **kwargs)
            made.append(dialog)
            return dialog
        with mock.patch.object(mods_dialogs, "ImportDialog", make):
            self.view.show_tab("mine")
            self.view.import_list.click()
        dialog, = made
        dialog.text.setPlainText(S_PLUS.id)
        dialog.confirm_button.click()
        self.assertIsNotNone(self.view.screen)
        self.assertEqual([entry.id for entry in self.view.screen.draft], [S_PLUS.id])


# M04 a list's screen ----------------------------------------------------------------------------------------------
class ListTools(Boards):
    def test_own_list_has_publish_and_check_list(self):
        made, screen = self.open_mine(visibility="link")
        self.assertIn("Publish", screen.tool_buttons)
        self.assertIn("Check list", screen.tool_buttons)
        self.assertNotIn("Unpublish", screen.tool_buttons)

    def test_publish_opens_communitys_flow_for_this_list_then_it_says_unpublish(self):
        made, screen = self.open_mine(mods=(S_PLUS, PRIMAL))
        screen.tool_buttons["Publish"].click()
        dialog = self.last(mods_community.PublishDialog)
        self.assertEqual(len(dialog.choices.buttons()), 1)
        self.assertTrue(dialog.confirm_button.isEnabled(), "this list is chosen already")
        dialog.confirm_button.click()
        self.assertEqual(self.server.lists[made.id]["visibility"], "public")
        self.assertEqual(screen.full.visibility, "public", "the screen read itself again")
        self.assertIn("Unpublish", screen.tool_buttons)
        self.assertNotIn("Publish", screen.tool_buttons)

    def test_a_followed_list_has_neither_publish_nor_unpublish(self):
        made, code = self.friends_list()
        self.api.follow(share_code=code)
        self.view.show_tab("following")
        self.cards("following")[0].more("Open")
        tools = self.view.screen.tool_buttons
        self.assertNotIn("Publish", tools)
        self.assertNotIn("Unpublish", tools)
        self.assertIn("Check list", tools)

    def test_check_list_opens_mod_doctor_with_the_mods_as_shown(self):
        from sharever_connect.views.mods_doctor import DoctorPanel
        made, screen = self.open_mine(mods=(S_PLUS, PRIMAL))
        screen.add_mod(SimpleNamespace(id=ETERNAL.id, title=ETERNAL.label))
        with mock.patch("sharever_connect.views.mods_doctor.DoctorPanel.__init__", return_value=None) as panel, \
                mock.patch.object(self.view.ai, "show") as show:
            screen.tool_buttons["Check list"].click()
        subject = panel.call_args.args[0]
        self.assertEqual([entry.id for entry in subject.item.mods], [S_PLUS.id, PRIMAL.id, ETERNAL.id])
        self.assertEqual(show.call_args.args[1], "Starter")
        self.assertIsInstance(show.call_args.args[0], DoctorPanel)


class InfoStrip(Boards):
    def cells(self, screen):
        return {caption: (value, detail) for caption, value, detail in screen.fact_words}

    def test_the_world_that_uses_an_older_revision_says_see_what_changed(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.link(made, revision=1)
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1)
        screen.load()
        self.assertEqual(self.cells(screen)["In Primal Sunday"], ("An older version", "See what changed"))
        screen.fact_links["See what changed"].click()
        dialog = self.last(mods_list.WhatChanged)
        self.assertEqual((dialog.old, dialog.new), (1, 2))
        self.assertEqual(dialog.confirm_button.text(), "Apply to Primal Sunday")

    def test_see_what_changed_is_a_link_on_the_sub_line_of_its_cell(self):
        """22 Dec (shot 05): "See what changed" was bigger than the other cells' sub-lines, 4 px lower and 2 px
        further right, and didn't look like a link. Now it is the sub-line's font and place, in the link's look."""
        from sharever_connect.components import LinkLine
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.link(made, revision=1)
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1)
        screen.load()
        self.view.resize(1100, 900)
        self.view.show()
        self.addCleanup(self.view.hide)
        for _ in range(3):
            QApplication.processEvents()
        link = screen.fact_links["See what changed"]
        self.assertIsInstance(link, LinkLine, "the app's link look")
        first = screen.fact_cells[0]
        saved = next(child for child in first.findChildren(QLabel) if child.text() == "2 saves")   # its sub-line
        self.assertEqual(link.font().pixelSize(), saved.font().pixelSize())
        self.assertEqual(link.property("role"), saved.property("role"))
        cell = link.parentWidget()
        self.assertEqual(link.geometry().topLeft() - cell.rect().topLeft(),
                         saved.geometry().topLeft() - first.rect().topLeft(), "the same place in its cell")
        self.assertEqual(link.contentsMargins(), saved.contentsMargins())
        clicked = []
        link.clicked.connect(lambda: clicked.append(True))
        link.click()
        self.assertEqual(clicked, [True])

    def test_my_lists_card_line_keeps_its_separators_with_the_next_item(self):
        made, _screen = self.open_mine(mods=(S_PLUS,))
        self.view.close_list()
        self.view.show_tab("mine")
        card = next(card for card in self.view.cards["mine"] if card.item.id == made.id)
        self.assertIsInstance(card.line, mods_parts.FactsLine)

    def test_a_world_on_the_newest_revision_says_so(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.link(made, revision=1)
        screen.render_facts()
        self.assertEqual(self.cells(screen)["In Primal Sunday"], ("The latest version", ""))
        self.assertNotIn("See what changed", screen.fact_links)

    def test_no_world_known_means_no_world_cell(self):
        made, screen = self.open_mine()
        self.assertFalse([caption for caption in self.cells(screen) if caption.startswith("In ")])

    def test_this_pc_and_steam_with_sizes_and_newer_badges(self):
        self.client.details = {S_PLUS.id: ModInfo(S_PLUS.id, S_PLUS.label, 50 * MB, "v1", 1766275200)}
        self.client.fetch = lambda ids: {PRIMAL.id: ModInfo(PRIMAL.id, "Primal Fear", int(2.9 * GB), "v9",
                                                            1766275200)}
        self.engine.states_by_id = {PRIMAL.id: UPDATE}
        made, screen = self.open_mine(mods=(S_PLUS, PRIMAL))
        cells = self.cells(screen)
        self.assertEqual(cells["On this PC"], ("1 of 2 ready", "2.9 GB"))
        self.assertEqual(cells["On Steam"][0], "1 newer version")
        self.assertTrue(cells["On Steam"][1].startswith("Primal Fear · "))
        self.assertEqual(screen.rows[PRIMAL.id].line.text(), "2.9 GB")
        self.assertEqual(screen.rows[S_PLUS.id].line.text(), "50 MB")
        self.assertTrue(screen.rows[PRIMAL.id].newer.isVisibleTo(self.view))
        self.assertFalse(screen.rows[S_PLUS.id].newer.isVisibleTo(self.view))
        self.assertEqual(screen.count.text(), "2 mods · 2.9 GB")
        self.assertIn(PRIMAL.id, self.client.details, "Steam's answer is kept for the next time")

    def test_without_ark_on_this_pc_the_strip_says_nothing_about_this_pc(self):
        self.client.engine = None
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.assertNotIn("On this PC", self.cells(screen))
        self.assertIn("Mods", self.cells(screen))
        self.assertEqual(screen.rows[S_PLUS.id].line.text(), f"ID {S_PLUS.id}", "no size known: its ID")

    def test_the_list_is_compared_off_the_ui_thread_once_per_set_of_mods(self):
        held = []
        with mock.patch.object(mods_list, "read_later", lambda owner, key, work, done: held.append((work, done))):
            made, screen = self.open_mine(mods=(S_PLUS,))
            self.assertEqual(self.engine.asked, [], "nothing read on the UI thread")
            screen.render()
            screen.read_on_pc()
        self.assertEqual(len(held), 1)
        work, done = held[0]
        done(work())
        self.assertEqual(self.engine.asked, [(S_PLUS.id,)])


class OnThisPc(unittest.TestCase):
    def test_unknown_mods_are_asked_of_steam_once(self):
        asked = []

        def fetch(ids):
            asked.append(tuple(ids))
            return {PRIMAL.id: ModInfo(PRIMAL.id, "Primal Fear", 5 * MB)}
        found = mod_sync.list_on_pc(FakeEngine({PRIMAL.id: MISSING}), [S_PLUS.id, PRIMAL.id, "111111111"],
                                    {S_PLUS.id: ModInfo(S_PLUS.id, "S+", 7 * MB)}, fetch)
        self.assertEqual(asked, [(PRIMAL.id,)], "a built-in or known mod isn't asked")
        self.assertEqual((found.total, found.ready, found.sizes), (3, 2, {S_PLUS.id: 7 * MB, PRIMAL.id: 5 * MB}))
        self.assertEqual(found.newer, ())

    def test_steam_not_answering_still_counts_this_pc(self):
        def fetch(_ids):
            raise OSError("offline")
        found = mod_sync.list_on_pc(FakeEngine(), [S_PLUS.id], {}, fetch)
        self.assertEqual((found.ready, found.sizes, found.fetched), (1, {}, {}))

    def test_no_ark_means_no_ready_count(self):
        found = mod_sync.list_on_pc(None, [S_PLUS.id], {S_PLUS.id: ModInfo(S_PLUS.id, "S+", 7 * MB)})
        self.assertEqual((found.ready, found.newer, found.sizes), (None, (), {S_PLUS.id: 7 * MB}))


class Drag(Boards):
    def point(self, screen, mod_id, below=False):
        row = screen.rows[mod_id]
        geometry = row.geometry()
        y = geometry.bottom() - 2 if below else geometry.top() + 2
        return QPointF(screen.list_card.mapToGlobal(geometry.topLeft()).x() + 20,
                       screen.list_card.mapToGlobal(geometry.topLeft()).y() + (y - geometry.top()))

    def test_rows_have_a_handle_and_keep_up_and_down(self):
        made, screen = self.open_mine(mods=(S_PLUS, PRIMAL, ETERNAL))
        row = screen.rows[PRIMAL.id]
        self.assertTrue(row.handle.isVisibleTo(self.view))
        self.assertTrue(row.up.isVisibleTo(self.view) and row.down.isVisibleTo(self.view))
        self.assertEqual(screen.order.text(), mods_list.DRAG_ORDER)

    def test_a_drag_shows_where_it_lands_and_the_drop_moves_it_once(self):
        made, screen = self.open_mine(mods=(S_PLUS, PRIMAL, ETERNAL, SPYGLASS))
        self.view.show()
        from PySide6.QtWidgets import QApplication
        QApplication.processEvents()
        first = screen.rows[S_PLUS.id]
        screen.dragged("start", first, self.point(screen, S_PLUS.id))
        renders = []
        with mock.patch.object(screen, "render_rows", side_effect=lambda: renders.append(1)):
            screen.dragged("move", first, self.point(screen, ETERNAL.id, below=True))
            self.assertTrue(screen.drop_line.isVisible())
            self.assertEqual(renders, [], "a move never lays the rows out again")
        screen.dragged("drop", first, self.point(screen, ETERNAL.id, below=True))
        self.assertFalse(screen.drop_line.isVisible())
        self.assertEqual([entry.id for entry in screen.draft], [PRIMAL.id, ETERNAL.id, S_PLUS.id, SPYGLASS.id])
        self.assertTrue(screen.save.isEnabled())
        self.view.hide()

    def test_move_to_keeps_the_order_rules(self):
        made, screen = self.open_mine(mods=(S_PLUS, PRIMAL, ETERNAL))
        self.assertFalse(screen.move_to(PRIMAL.id, 1), "onto itself")
        self.assertFalse(screen.move_to(PRIMAL.id, 2), "just below itself")
        self.assertTrue(screen.move_to(ETERNAL.id, 0))
        self.assertEqual([entry.id for entry in screen.draft], [ETERNAL.id, S_PLUS.id, PRIMAL.id])
        self.assertTrue(screen.move_to(ETERNAL.id, 3))
        self.assertEqual([entry.id for entry in screen.draft], [S_PLUS.id, PRIMAL.id, ETERNAL.id])

    def test_a_followed_list_has_no_handles(self):
        made, code = self.friends_list()
        self.api.follow(share_code=code)
        self.view.show_tab("following")
        self.cards("following")[0].more("Open")
        row = next(iter(self.view.screen.rows.values()))
        self.assertFalse(row.handle.isVisibleTo(self.view))
        self.assertIsNone(row.on_drag)


class Description(Boards):
    def test_the_description_is_saved_with_the_list(self):
        made, screen = self.open_mine()
        self.assertTrue(screen.description.isVisibleTo(self.view))
        screen.description.setPlainText("Hard dinos for three friends. https://example.com/rules")
        self.assertTrue(screen.save.isEnabled(), "links are fine in a private list")
        screen.save.click()
        self.assertEqual(self.server.lists[made.id]["description"],
                         "Hard dinos for three friends. https://example.com/rules")
        self.assertEqual(screen.full.revision, 2)

    def test_it_holds_600_characters_of_plain_text(self):
        made, screen = self.open_mine()
        screen.description.setPlainText("x" * 650)
        self.assertEqual(len(screen.description.toPlainText()), 600)
        self.assertEqual(screen.about_count.text(), "600 / 600")

    def test_a_public_lists_link_is_refused_on_the_description(self):
        made, screen = self.open_mine(visibility="link")
        self.api.publish(made.id)
        screen.load()
        screen.description.setPlainText("Rules at www.example.com")
        screen.save.click()
        self.assertEqual(screen.about_note.text.text(), mods_list.NO_LINKS)
        self.assertEqual(self.server.lists[made.id]["revision"], 1, "nothing saved")
        screen.description.setPlainText("Hard dinos for three friends.")
        self.assertEqual(screen.about_note.text.text(), "", "typing clears it")
        screen.save.click()
        self.assertEqual(self.server.lists[made.id]["description"], "Hard dinos for three friends.")

    def test_a_followed_lists_description_is_read_only_text(self):
        made, code = self.friends_list()
        self.server.lists[made.id]["description"] = "For the weekend."
        self.api.follow(share_code=code)
        self.view.show_tab("following")
        self.cards("following")[0].more("Open")
        screen = self.view.screen
        self.assertFalse(screen.description.isVisibleTo(self.view))
        self.assertEqual(screen.about_text.text(), "For the weekend.")

    def test_rename_keeps_an_unsaved_description(self):
        made, screen = self.open_mine()
        screen.description.setPlainText("Draft words")
        with mock.patch.object(mods_dialogs.NameDialog, "ask", return_value="Renamed"):
            screen.tool_buttons["Rename"].click()
        self.assertEqual(screen.description.toPlainText(), "Draft words")
        self.assertTrue(screen.dirty())


class FakeServerRules(unittest.TestCase):
    def test_no_links_only_for_a_public_list(self):
        server = FakeModsServer()
        api = mods_api.ModsApi(server.post)
        made = api.save(name="Pack", mods=[S_PLUS], visibility="link")
        saved = api.save(name="Pack", mods=[S_PLUS], list_id=made.id, expected_revision=1,
                         description="see https://example.com")
        self.assertEqual(saved.revision, 2)
        # sharever.app refuses to publish a list whose words carry a link, so the link goes before Publish
        api.save(name="Pack", mods=[S_PLUS], list_id=made.id, expected_revision=2, description="Plain words")
        api.publish(made.id)
        with self.assertRaises(ModsError) as caught:
            api.save(name="Pack", mods=[S_PLUS], list_id=made.id, expected_revision=3, description="see example.com")
        self.assertEqual((caught.exception.field, caught.exception.reason), ("description", "no_links"))

    def test_size_and_saved_fields_are_absent_unless_set(self):
        server = FakeModsServer()
        api = mods_api.ModsApi(server.post)
        made = api.save(name="Pack", mods=[S_PLUS])
        self.assertIsNone(made.size_bytes)
        self.assertEqual((made.saved_by, made.saved_at), (None, None))
        server.revision_meta = True
        server.sizes[made.id] = 123
        again = api.get(made.id)
        self.assertEqual((again.size_bytes, again.saved_by), (123, "Me"))
        self.assertRegex(again.saved_at, r"^2026-12-21T")

    def test_unpublish_is_a_route(self):
        self.assertIn("modlists/unpublish", mods_api.REQUESTS)
        self.assertTrue(mods_api.valid_request("modlists/unpublish", {"id": "0b6a9a1e-3c3f-4a55-9d3e-7d3c1b2a4f11"}))
        self.assertFalse(mods_api.valid_request("modlists/unpublish", {}))


# M05 / M06 Share --------------------------------------------------------------------------------------------------
class ShareCommunity(Boards):
    def share(self, made):
        self.view.show_tab("mine")
        next(card for card in self.cards("mine") if card.item.id == made.id).buttons["Share"].click()
        return self.last(mods_dialogs.ShareDialog)

    def test_a_private_list_can_be_published_from_share(self):
        made = self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], visibility="link")
        dialog = self.share(made)
        self.assertTrue(dialog.publish.isVisibleTo(dialog))
        self.assertFalse(dialog.unpublish.isVisibleTo(dialog))
        self.assertEqual(dialog.community_line.text(), mods_dialogs.COMMUNITY_OFF)
        dialog.publish.click()
        self.assertEqual(self.confirms[-1], ("Publish Starter to Community?", "Publish"))
        self.assertEqual(self.server.lists[made.id]["visibility"], "public")
        self.assertEqual(dialog.community_title.text(), "In Community")
        self.assertTrue(dialog.unpublish.isVisibleTo(dialog))
        self.assertFalse(any(row.isEnabled() for row in dialog.rows.values()))
        self.assertEqual(self.toasts[-1], ("In Community", "Starter"))

    def test_a_public_list_says_anyone_can_find_it_once_and_unpublishes(self):
        made = self.api.save(name="Starter", mods=[S_PLUS], visibility="link")
        self.api.publish(made.id)
        self.server.follows[("friend", made.id)] = 1
        dialog = self.share(made)
        shown = " ".join(child.text() for child in dialog.findChildren(QLabel) if child.isVisibleTo(dialog))
        self.assertEqual(len(re.findall(r"anyone can find", shown, re.I)), 1, shown)
        self.assertRegex(dialog.community_line.text(), r"^Anyone can find and follow\u00a0it · 1 follower · published")
        self.assertTrue(mods_dialogs.PUBLIC_NOTE.endswith("who\u00a0sees\u00a0it."), "never a lone “it.”")
        self.answer = False
        dialog.unpublish.click()
        self.assertEqual(self.server.lists[made.id]["visibility"], "public")
        self.answer = True
        dialog.unpublish.click()
        self.assertEqual(self.confirms[-1], ("Take it out of Community?", "Unpublish"))
        self.assertEqual(self.server.lists[made.id]["visibility"], "link")
        self.assertTrue(dialog.publish.isVisibleTo(dialog))

    def test_a_refused_publish_names_the_mod_in_place(self):
        made = self.api.save(name="Odd", mods=[S_PLUS, ModEntry("1111111111", "Not an ARK item")], visibility="link")
        dialog = self.share(made)
        dialog.publish.click()
        self.assertEqual(dialog.status.text.text(), "Steam couldn’t confirm Not an ARK item. Remove or replace it, "
                                                    "then publish.")
        self.assertEqual(self.server.lists[made.id]["visibility"], "link")
        self.assertTrue(dialog.publish.isEnabled())

    def test_new_code_and_private_are_app_dialogs_with_their_icon(self):
        seen = []
        with mock.patch.object(mods_dialogs, "confirm", lambda *args, **kwargs: seen.append(
                (args[1], kwargs.get("glyph"))) or True):
            made = self.api.save(name="Starter", mods=[S_PLUS], visibility="link")
            dialog = self.share(made)
            dialog.new_code.click()
            dialog.rows["private"].click()
        self.assertEqual(seen, [("Make a new code?", "Refresh"), ("Make it private?", "Lock")])

    def test_the_confirm_is_the_apps_dialog(self):
        made = []
        with mock.patch.object(Dialog, "exec", lambda dialog: made.append(dialog) or Dialog.DialogCode.Accepted):
            self.assertTrue(REAL_CONFIRM(None, "Make a new code?", "Words", "New code", glyph="Refresh"))
        dialog, = made
        self.assertEqual((dialog.heading.text(), dialog.confirm_button.text(), dialog.cancel_button.text()),
                         ("Make a new code?", "New code", "Cancel"))


class History(Boards):
    def test_each_revision_has_a_one_line_summary_and_see_what_changed(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL, ETERNAL], list_id=made.id, expected_revision=1)
        self.api.save(name="Starter", mods=[ETERNAL, S_PLUS, PRIMAL], list_id=made.id, expected_revision=2)
        self.api.save(name="Starter", mods=[ETERNAL, S_PLUS, PRIMAL, SPYGLASS], list_id=made.id, expected_revision=3)
        self.link(made, revision=3)
        screen.load()
        screen.tool_buttons["History"].click()
        history = self.last(mods_list.HistoryDialog)
        words = {revision: line.text() for revision, line in history.summaries.items()}
        self.assertEqual(words[4], "Awesome Spyglass! added")
        self.assertEqual(words[3], "ARK Eternal moved")
        self.assertEqual(words[2], "+2 mods")
        self.assertEqual(words[1], "first version")
        self.assertEqual(history.buttons[("look", 4)].text(), "See what changed")
        pills = [pill.text.text() for pill in history.findChildren(mods_list.Pill)]
        self.assertIn("In Primal Sunday", pills)

    def test_every_row_keeps_its_buttons_on_the_right_beside_its_words(self):
        """22 Dec (shot 06): Revision 2, with its "In Ragnarok Trio" pill, put its two buttons on a second line at
        the left while the other rows kept theirs on the right. Every row lays out the same: the buttons on the
        right beside the words, the title and pills making room on their own side."""
        from PySide6.QtCore import QPoint
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1)
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL, ETERNAL], list_id=made.id, expected_revision=2)
        self.view.model._worlds = lambda: [(WORLD, "Ragnarok Trio of the Friday friends")]
        self.link(made, revision=2)
        screen.load()
        screen.tool_buttons["History"].click()
        history = self.last(mods_list.HistoryDialog)
        self.addCleanup(history.deleteLater)
        self.addCleanup(history.hide)   # a modal dialog left open blocks the next tests' mouse
        history.show()
        history.arrival.finish()
        for _ in range(3):
            QApplication.processEvents()

        def box(widget):
            return widget.geometry().translated(widget.parentWidget().mapTo(history, QPoint(0, 0)))

        rights, columns = set(), {}
        for revision in (3, 2, 1):
            title = history.titles[revision]
            words_top, words_bottom = box(title).top(), box(history.summaries[revision]).bottom()
            self.assertGreaterEqual(title.width(), title.sizeHint().width(), "the title whole")
            controls = [history.buttons[key] for key in (("look", revision), ("use", revision))
                        if key in history.buttons]
            self.assertTrue(controls)
            for control in controls:
                centre = box(control).center().y()
                self.assertTrue(words_top <= centre <= words_bottom + 2,
                                f"Row {revision}: {control.text()} beside the words, not under them")
                self.assertGreater(box(control).left(), box(title).right(), "right of the title")
            for key in (("look", revision), ("use", revision)):
                if key in history.buttons:
                    columns.setdefault(key[0], set()).add(box(history.buttons[key]).left())
            row = controls[0].parentWidget().layout()
            last = row.itemAt(row.count() - 1).widget()   # the row's last action, its room kept when hidden
            rights.add(box(last).right())
        self.assertEqual(len(rights), 1, f"every row's actions end at the same right edge: {rights}")
        # One column per action on every row (22 Dec, shot 06: the newest row's See what changed sat at x 737,
        # the others' at 603)
        self.assertEqual({kind: len(lefts) for kind, lefts in columns.items()}, {"look": 1, "use": 1}, columns)
        pill = next(pill for pill in history.findChildren(mods_list.Pill) if "Ragnarok" in pill.text.text())
        self.assertLessEqual(box(pill).right(), min(box(history.buttons[("look", 2)]).left(),
                                                    box(history.buttons[("use", 2)]).left()), "the pill keeps left")

    def test_rows_say_when_with_latest_on_the_newest_and_never_a_number(self):
        """23 Dec: "Revision 8" meant nothing to the owner. A row is named by when it was saved, the newest has a
        "Latest" pill (a word, not only a colour), and no version number is on screen."""
        self.server.history_live = True
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1)
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL, ETERNAL], list_id=made.id, expected_revision=2)
        screen.load()
        self.assertEqual(screen.fact_words[0], ("This list", "Saved 21\u00a0Dec", "3 saves"))
        screen.tool_buttons["History"].click()
        history = self.last(mods_list.HistoryDialog)
        self.assertEqual(sorted(history.titles), [1, 2, 3])
        for title in history.titles.values():
            self.assertRegex(title.text(), r"^(Today \d\d:\d\d|\d+\u00a0Dec \d\d:\d\d)$")
        latest = [pill for pill in history.findChildren(mods_list.Pill) if pill.text.text() == "Latest"]
        self.assertEqual(len(latest), 1)
        newest_row = history.titles[3].parentWidget()
        self.assertIs(latest[0].parentWidget(), newest_row, "on the newest row only")
        shown = " ".join(child.text() for child in history.findChildren(QLabel))
        self.assertNotRegex(shown, r"(?i)\brevisions?\b|\bnewest\b")

    def test_a_row_whose_time_isnt_known_counts_saves_back(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1)
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL, ETERNAL], list_id=made.id, expected_revision=2)
        screen.load()
        self.server.saved_at.clear()
        with mock.patch.object(screen.model, "get", lambda *args, **kwargs: None), \
                mock.patch.object(screen.model, "history", lambda *args, **kwargs: None):
            screen.tool_buttons["History"].click()
        history = self.last(mods_list.HistoryDialog)
        self.assertRegex(history.titles[3].text(), r"^(Today \d\d:\d\d|\d+\u00a0Dec \d\d:\d\d)$")
        self.assertEqual((history.titles[2].text(), history.titles[1].text()), ("1 save earlier", "2 saves earlier"))

    def test_a_revision_that_isnt_kept_has_no_summary(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1)
        del self.server.lists[made.id]["history"][1]
        screen.load()
        screen.tool_buttons["History"].click()
        history = self.last(mods_list.HistoryDialog)
        self.assertRegex(history.titles[2].text(), r"^\d+\u00a0Dec \d\d:\d\d$", "when")
        self.assertTrue(history.summaries[2].isHidden(), "no summary it can't make")

    def test_summary_words_from_the_servers_counts(self):
        change = mods_api.RevisionChange(4, None, None, 2, 0, 1, 0, True)
        self.assertEqual(mods_parts.count_summary(change), "+2 mods, 1 moved, settings changed")
        change = mods_api.RevisionChange(4, None, None, 0, 1, 0, 2, False)
        self.assertEqual(mods_parts.count_summary(change), "−1 mod, 2 turned on or off")
        self.assertEqual(mods_parts.count_summary(mods_api.RevisionChange(4, None, None, 0, 0, 0, 0, False)),
                         "name or text only")

    def test_summary_words(self):
        found = mods_parts.changes((S_PLUS, PRIMAL, ETERNAL), (PRIMAL, S_PLUS, SPYGLASS, ModEntry(ETERNAL.id, "", False)))
        self.assertEqual(mods_parts.change_summary(found), "+1 mod, 1 moved, 1 turned off")
        self.assertEqual(mods_parts.change_summary([], True), "settings changed")
        self.assertEqual(mods_parts.change_summary([]), "name or text only")


class LongNames(Boards):
    def test_a_long_name_stays_on_one_line_with_the_whole_name_on_hover(self):
        name = "Primal Sunday with the friends from the Friday server"
        _made, screen = self.open_mine(name=name)
        self.view.resize(420, 600)
        self.view.show()
        self.addCleanup(self.view.hide)
        for _ in range(5):
            QApplication.processEvents()
        title = screen.title
        self.assertEqual(title.text(), name)
        self.assertFalse(title.wordWrap())
        self.assertTrue(title.shown_text().endswith("…"))
        from sharever_connect.components import plain_tip
        self.assertEqual(title.toolTip(), plain_tip(name), "the whole name on hover")
        self.assertGreaterEqual(title.height(), title.sizeHint().height())
        self.view.resize(2000, 600)
        for _ in range(5):
            QApplication.processEvents()
        self.assertEqual(title.shown_text(), name)
        pill = screen.pill
        self.assertLess(pill.geometry().left() - title.geometry().right(), 40, "the badge right after the name")


class HistoryInOneCall(Boards):
    """website 2c1e4e9: modlists/history gives History's summaries in one call; an older server still works."""

    def four_revisions(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL, ETERNAL], list_id=made.id, expected_revision=1)
        self.api.save(name="Starter", mods=[ETERNAL, S_PLUS, PRIMAL], list_id=made.id, expected_revision=2)
        self.api.save(name="Starter", mods=[ETERNAL, S_PLUS, PRIMAL, SPYGLASS], list_id=made.id, expected_revision=3)
        screen.load()
        return made, screen

    def open_history(self, screen):
        start = len(self.server.calls)
        screen.tool_buttons["History"].click()
        history = self.last(mods_list.HistoryDialog)
        return history, [path for path, _ in self.server.calls[start:]]

    def test_history_answering_after_its_dialog_closed_does_nothing(self):
        import shiboken6
        self.server.history_live = True
        made, screen = self.four_revisions()
        model, held = screen.model, []
        with mock.patch.object(model, "history", lambda list_id, then, on_error=None, limit=None: held.append(then)):
            history, _paths = self.open_history(screen)
        found = self.api.history(made.id, 4)
        shiboken6.delete(history)
        held[0](found)   # the dialog's labels are gone: nothing is touched

    def test_one_call_gives_every_summary(self):
        self.server.history_live = True
        made, screen = self.four_revisions()
        history, paths = self.open_history(screen)
        self.assertEqual(paths, ["modlists/history"], "one call, no revision read one by one")
        self.assertEqual(self.server.calls[-1][1], {"id": made.id, "limit": 4})
        words = {revision: line.text() for revision, line in history.summaries.items()}
        self.assertEqual(words, {4: "+1 mod", 3: "1 moved", 2: "+2 mods", 1: "first version"})
        for revision, title in history.titles.items():   # each row is named by when it was saved
            self.assertRegex(title.text(), r"^\d+\u00a0Dec \d\d:\d\d$", revision)

    def test_a_revision_whose_one_before_isnt_kept_says_only_when(self):
        self.server.history_live = True
        made, screen = self.four_revisions()
        del self.server.lists[made.id]["history"][2]
        history, _paths = self.open_history(screen)
        self.assertRegex(history.titles[3].text(), r"^\d+\u00a0Dec \d\d:\d\d$")
        self.assertTrue(history.summaries[3].isHidden(), "nothing to compare it with")
        self.assertTrue(history.summaries[2].isHidden(), "a revision not kept has no line")

    def test_an_older_server_reads_each_revision_and_isnt_asked_again(self):
        made, screen = self.four_revisions()   # history_live False: 404 with no body
        history, paths = self.open_history(screen)
        self.assertEqual(paths[0], "modlists/history")
        self.assertEqual(paths[1:], ["modlists/get"] * 3, "today's reads, one per revision")
        self.assertEqual(history.summaries[3].text(), "ARK Eternal moved")
        self.assertTrue(self.view.model.history_missing)
        self.assertFalse(history.status.isVisibleTo(history) and history.status.text.text())
        _again, paths = self.open_history(screen)
        self.assertNotIn("modlists/history", paths, "not asked again this session")

    def test_a_list_that_cant_be_read_shows_the_error(self):
        self.server.history_live = True
        made, screen = self.four_revisions()
        del self.server.lists[made.id]
        history, paths = self.open_history(screen)
        self.assertEqual(paths, ["modlists/history"] + ["modlists/get"] * 3)
        self.assertFalse(self.view.model.history_missing, "the route is there: the list is what's missing")
        self.assertEqual(history.status.text.text(), self.view.model.words(ModsError("not_found", 404)))

    def test_another_failure_reads_nothing_more(self):
        self.server.history_live = True
        _made, screen = self.four_revisions()
        self.server.fail["modlists/history"] = (429, {"error": "rate_limited", "retryAfterSec": 60})
        history, paths = self.open_history(screen)
        self.assertEqual(paths, ["modlists/history"])
        self.assertFalse(self.view.model.history_missing)
        self.assertTrue(history.summaries[3].isHidden())


class SizesFromGet(Boards):
    """website 2c1e4e9: modlists/get and modlists/revision carry sizeBytes too; shown wherever it's sent."""

    def test_the_lists_screen_and_a_codes_preview_show_the_servers_size(self):
        made = self.api.save(name="Island weekend", mods=[S_PLUS, PRIMAL], visibility="link")
        self.server.steam_sizes = {S_PLUS.id: 2 * GB, PRIMAL.id: 5 * GB}
        self.assertIsNone(self.api.get(made.id).size_bytes, "not before the Publish")
        self.server.get_sizes = True
        full = self.api.get(made.id)
        self.assertEqual(full.size_bytes, 7 * GB)
        self.assertEqual(self.api.revision(made.id, 1).size_bytes, 7 * GB)
        self.assertIn("· 7 GB ·", mods_parts.list_line(full, full.mods))
        self.server.steam_sizes[PRIMAL.id] = None
        self.assertIsNone(self.api.get(made.id).size_bytes, "null: one mod's size unknown")
        self.assertNotIn("GB", mods_parts.list_line(self.api.get(made.id), full.mods))
        self.server.steam_sizes[PRIMAL.id] = 5 * GB
        self.view.show_tab("mine")
        card = next(card for card in self.cards("mine") if card.item.id == made.id)
        card.more("Open")
        screen = self.view.screen
        self.assertEqual(screen.total_size(), 7 * GB)
        self.assertIn("7 GB", screen.count.text())


# M09 What changed -------------------------------------------------------------------------------------------------
class WhatChangedBoard(Boards):
    def followed(self):
        made, code = self.friends_list(mods=(S_PLUS,))
        self.api.follow(share_code=code)
        self.new_revision(made.id, (S_PLUS, PRIMAL))
        return made

    def test_saved_by_and_when_show_only_when_the_revision_carries_them(self):
        made = self.followed()
        item = self.api.get(made.id)
        dialog = mods_list.WhatChanged(None, self.view.model, item, 1, 2)
        self.assertEqual((dialog.detail.text(), dialog.detail.isHidden()), ("", True))
        self.server.revision_meta = True
        self.server.saved_at[(made.id, 2)] = "2026-12-21T14:02:00Z"
        dialog = mods_list.WhatChanged(None, self.view.model, item, 1, 2)
        self.assertRegex(dialog.detail.text(), r"^Saved by Bence (today \d\d:\d\d|21\u00a0Dec)$")

    def test_added_mods_show_their_size_when_known(self):
        made = self.followed()
        self.client.details = {PRIMAL.id: ModInfo(PRIMAL.id, "Primal Fear", 310 * MB)}
        dialog = mods_list.WhatChanged(None, self.view.model, self.api.get(made.id), 1, 2)
        self.assertEqual(dialog.row_words, ["Added · 310 MB"])
        self.client.details = {}
        dialog = mods_list.WhatChanged(None, self.view.model, self.api.get(made.id), 1, 2)
        self.assertEqual(dialog.row_words, ["Added"])

    def test_your_world_on_the_older_revision_gets_a_box_and_apply(self):
        made = self.followed()
        self.client.details = {PRIMAL.id: ModInfo(PRIMAL.id, "Primal Fear", 310 * MB)}
        self.link(made, revision=1, sync="pinned")
        dialog = mods_list.WhatChanged(self.view, self.view.model, self.api.get(made.id), 1, 2, seen=True)
        self.assertEqual((dialog.confirm_button.text(), dialog.cancel_button.text()),
                         ("Apply to Primal Sunday", "Not now"))
        self.assertEqual(dialog.world_title.text(), "Primal Sunday uses an older version of this list")
        self.assertEqual(dialog.world_line.text(), "Apply moves it to the newer version at its next start. 310 MB "
                                                   "to download.")
        self.assertIsNone(dialog.world, "Apply is the one way to a world here")
        self.assertNotIn("worlds/update", [path for path, _ in self.site.calls])
        dialog.confirm_button.click()
        use = self.last(mods_dialogs.UseInWorld)
        self.assertTrue(use.world_rows[WORLD].isChecked())
        self.assertTrue(use.sync_rows["pinned"].isChecked(), "the link keeps its way")
        self.assertNotIn("worlds/update", [path for path, _ in self.site.calls], "nothing before Use")
        use.confirm_button.click()
        self.assertEqual([entry["id"] for entry in self.site.mods], [S_PLUS.id, PRIMAL.id])
        self.assertEqual(self.server.worlds[WORLD]["modlistRevision"], 2)
        self.assertEqual(self.server.follows[("me", made.id)], 2, "read: marked seen")

    def test_not_now_changes_nothing(self):
        made = self.followed()
        self.link(made, revision=1)
        dialog = mods_list.WhatChanged(self.view, self.view.model, self.api.get(made.id), 1, 2)
        dialog.cancel_button.click()
        self.assertFalse([dialog_ for dialog_ in self.dialogs if isinstance(dialog_, mods_dialogs.UseInWorld)])
        self.assertNotIn("worlds/update", [path for path, _ in self.site.calls])

    def test_a_world_you_dont_own_gets_no_apply(self):
        made = self.followed()
        other = "1b6a9a1e-3c3f-4a55-9d3e-7d3c1b2a4f10"
        self.view.model.remember_link(other, made.id, revision=1, sync="follow")
        dialog = mods_list.WhatChanged(self.view, self.view.model, self.api.get(made.id), 1, 2)
        self.assertEqual(dialog.confirm_button.text(), "Got it")
        self.assertIsNone(dialog.cancel_button)

    def test_a_world_already_on_the_newer_revision_gets_no_box(self):
        made = self.followed()
        self.link(made, revision=2)
        dialog = mods_list.WhatChanged(self.view, self.view.model, self.api.get(made.id), 1, 2)
        self.assertIsNone(dialog.world_box)

    def test_a_profile_applies_through_its_own_preview(self):
        made = self.api.save(name="Rates", kind="world", mods=[S_PLUS],
                             settings=Settings(ini="[ServerSettings]\nXPMultiplier=2\n", map_id="TheIsland"))
        self.api.save(name="Rates", kind="world", mods=[S_PLUS, PRIMAL], list_id=made.id, expected_revision=1,
                      settings=Settings(ini="[ServerSettings]\nXPMultiplier=3\n", map_id="TheIsland"))
        self.link(made, revision=1)
        dialog = mods_list.WhatChanged(self.view, self.view.model, self.api.get(made.id), 1, 2)
        dialog.confirm_button.click()
        use = self.last(mods_kinds.UseProfileInWorld)
        self.assertTrue(use.world_rows[WORLD].isChecked())
        self.assertIsNotNone(use.reply, "its preview was read")


# Worlds hold 200,000 characters of INI ----------------------------------------------------------------------------
class WorldIniSize(Boards):
    def test_the_limit_is_200000_characters(self):
        self.assertEqual(mods_api.WORLD_INI_MAX, 200_000)

    def test_a_profile_within_it_is_sent_and_one_over_it_is_not(self):
        updates = []

        def call(path, body, callback, _words=""):
            if path == "worlds/update":
                updates.append(body)
            callback({"revision": 2}, None, None)
            return True
        self.view.model._world_call = call
        long = "[ServerSettings]\n" + "a=" + "é" * 150_000   # 150,019 characters (300 KB in UTF-8)
        full = SimpleNamespace(kind="settings", settings=Settings(ini=long), id="x", revision=1, mods=())
        problems = []
        self.view.model.use_profile_in_world(WORLD, full, 1, lambda _r: None, problems.append)
        self.assertEqual((len(updates), problems), (1, []), "150,000 characters fit (more than 64 KB)")
        over = SimpleNamespace(kind="settings", settings=Settings(ini="a=" + "b" * 200_000), id="x", revision=1,
                               mods=())
        self.view.model.use_profile_in_world(WORLD, over, 1, lambda _r: None, problems.append)
        self.assertEqual((len(updates), problems), (1, [mods_page.TOO_LONG_FOR_WORLD]))
        self.assertIn("200,000 characters", mods_page.TOO_LONG_FOR_WORLD)


if __name__ == "__main__":
    unittest.main()
