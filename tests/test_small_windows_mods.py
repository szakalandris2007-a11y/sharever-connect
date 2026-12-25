"""The Mods page and Connect's dialogs in small windows, as tests/test_small_windows.py checks the other pages: every
tab, a list of forty mods with long names, a mod's details, and each dialog on the four smallest work areas (1366x768
at 175 % leaves 780x390). A dialog may never be taller or wider than the screen, and its buttons stay in view.
Against the tests' fake of sharever.app; nothing reaches the network."""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea, QVBoxLayout, QWidget

from sharever_connect import ark_profiles
from sharever_connect.components import Dialog, stable_gutter
from sharever_connect import mods_ai, mods_api
from sharever_connect.mods_api import ModEntry
from sharever_connect.views import (collection_link, mods_browse, mods_builder, mods_community, mods_dialogs, mods_doctor,
                                    mods_import, mods_kinds, mods_list)
from sharever_connect.workshop_search import WorkshopItem
from tests import test_mods_lists_boards as boards, test_ui   # by its module: a test class imported by name runs again here
from tests.layout_fit import every_problem, small_windows
from tests.test_small_windows import FORTY, LONG_MOD, LONG_PERSON, LONG_WORLD, WORLD, Walk

TOP_BAR = 76
LONG_LIST = "Primal Sunday with everybody from the Friday night server"
RATES = "[ServerSettings]\nXPMultiplier=2\nTamingSpeedMultiplier=5\nHarvestAmountMultiplier=3\n"
# What an AI answer and a quoted page can hold: a word of 300 letters and an address without a single break
LONG_WORD = ("Pneumonoultramicroscopicsilicovolcanoconiosis" * 7)[:300]
ADDRESS = "https://steamcommunity.com/workshop/filedetails/discussion/839162288/" + "3183345176718249751" * 14
SAYS = f"Read the page before the next start. {LONG_WORD} is what the log says, and {ADDRESS} is where it was found. "
WIDE_SIZES = ((1360, 900), (1920, 1080))
AREAS = sorted({area for _size, area in small_windows()})[:4]


class PageWindow(QWidget):
    """A page in a scroll area with the room Connect's window leaves it: no sidebar, no top bar of its own."""

    def __init__(self, page):
        super().__init__()
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        stable_gutter(self.area)
        self.area.setWidget(page)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.area)

    def resize(self, width, height):
        super().resize(width - (68 if width < 940 else 280), max(200, height - TOP_BAR))


class DialogLook:
    """Shows each dialog a page opens on the current work area and notes what is wrong with it."""

    def watch_dialogs(self):
        self.screen_size, self.seen, self.shown_dialogs = AREAS[0], [], set()

        def screen(_dialog):
            return SimpleNamespace(availableGeometry=lambda: QRect(0, 0, *self.screen_size))
        for name, value in (("screen", screen), ("exec", lambda dialog: self.look_at(dialog)),
                            ("open", lambda dialog: self.look_at(dialog)), ("show", lambda dialog: self.look_at(dialog))):
            patcher = mock.patch.object(Dialog, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def look_at(self, dialog):
        QWidget.setVisible(dialog, True)
        dialog.arrival.finish()
        self.walk.settle(0.01)
        dialog.fit()
        self.walk.settle()
        name = f"{type(dialog).__name__} {dialog.heading.text()[:40]!r} on {self.screen_size[0]}x{self.screen_size[1]}"
        self.shown_dialogs.add(type(dialog).__name__)
        found = every_problem(dialog)
        if dialog.height() > self.screen_size[1] or dialog.width() > self.screen_size[0]:
            found.append(f"{dialog.width()}x{dialog.height()} px: larger than the screen")
        for control in dialog.findChildren(QPushButton):
            if not control.isVisibleTo(dialog) or dialog.scroller is not None and dialog.scroller.isAncestorOf(control):
                continue
            box = QRect(control.mapTo(dialog, control.rect().topLeft()), control.size())
            if not dialog.rect().contains(box) and not self.scrolls(control, dialog):
                found.append(f"button {control.text() or control.accessibleName()!r} can't be reached")
        self.walk.note(name, dialog, found)
        QWidget.setVisible(dialog, False)
        return 0

    @staticmethod
    def scrolls(widget, root):
        while widget is not None and widget is not root:
            if widget.objectName() == "qt_scrollarea_viewport":
                return True
            widget = widget.parentWidget()
        return False

    def each_screen(self, *openers):
        for self.screen_size in AREAS:
            for opener in openers:
                opener()
                self.walk.settle()


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class SmallModsTests(DialogLook, boards.Boards):
    def fake_exec(self, dialog):
        self.dialogs.append(dialog)
        return self.look_at(dialog)

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch("sharever_connect.platform.system_reduces_motion", return_value=True))
        self.server.names.update(friend=LONG_PERSON)
        self.view.model._worlds = lambda: [(boards.WORLD, LONG_WORLD), ("w-2", "Ragnarok Trio"), ("w-3", "Duo")]
        self.host = PageWindow(self.view)
        self.host.show()
        self.addCleanup(self.host.deleteLater)
        self.walk = Walk(boards.QApplication.instance(), self.host)
        self.watch_dialogs()

    def tearDown(self):
        self.host.hide()
        super().tearDown()

    def forty(self):
        return [ModEntry(str(731604991 + n * 1013), LONG_MOD if n % 5 == 0 else f"Primal Fear part {n}")
                for n in range(40)]

    def done(self):
        self.assertEqual(self.walk.found, [], f"{len(self.walk.found)}\n" + "\n".join(self.walk.found))

    def test_the_mods_page(self):
        view = self.view
        mine = self.api.save(name=LONG_LIST, mods=self.forty(), visibility="link",
                             description="Harder dinos and easy building for three friends on Ragnarok. " * 3)
        self.api.save(name=LONG_LIST, mods=self.forty()[:-1], list_id=mine.id, expected_revision=1)
        self.server.follows[("friend", mine.id)] = 1
        self.server.sizes[mine.id] = int(12.3 * boards.GB)
        self.link(mine)
        for n in range(3):
            made, _code = self.friends_list(name=f"{LONG_PERSON}’s Primal pack {n}")
            self.server.lists[made.id]["visibility"] = "public"
            self.server.follows[("me", made.id)] = 1
        for tab in ("browse", "mine", "following", "community"):
            view.show_tab(tab)
            self.walk.settle(0.05)
            self.walk.check(f"Mods › {tab}", view)
        view.show_tab("mine")
        next(card for card in self.cards("mine") if card.item.id == mine.id).more("Open")
        screen = view.screen
        self.walk.settle(0.05)
        self.walk.check("A list of forty mods", view)
        self.each_screen(*(lambda b=screen.tool_buttons[name]: b.click()
                           for name in ("History", "Share") if name in screen.tool_buttons),
                         screen.rename, screen.use_in_world)
        view.model._worlds = lambda: [(boards.WORLD, "Ragnarok Trio of the Friday friends")]   # its pill still fits
        self.each_screen(screen.tool_buttons["History"].click)
        view.close_list()
        self.each_screen(view.start_list, lambda: view.open_import_any("collection"),
                         lambda: view.open_import_any("paste"), view.open_code)
        view.open_mod(WorkshopItem(self.forty()[0].id, LONG_MOD, requires=tuple(e.id for e in self.forty()[1:9])))
        self.walk.settle(0.1)
        self.walk.check("A mod's details", view.sheet)
        self.done()

    # Long texts from outside (24 Dec, the owner: a Deep check's words cut at the right edge, never to be read whole) ----
    def long_sources(self):
        """A page's title of 200 characters, the most Connect takes; an address as a title; a long word; a quote."""
        page = "https://steamcommunity.com/sharedfiles/filedetails/?id="
        titles = ("Steam Community :: Discussion :: Which mods have to load above Primal Fear, and why the server stops "
                  "at the first dino of the night when they do not, with every answer of its author since 2019 & more",
                  ADDRESS[:200], LONG_WORD[:200], "Workshop page")
        return tuple(mods_api.Source(title, f"{page}{100000 + n}", 1 + n, SAYS[:600] if n != 3 else "")
                     for n, title in enumerate(titles))

    def long_findings(self, mods):
        ids = tuple(entry.id for entry in mods)
        order = (ids[-1], *ids[:-1])
        kinds = (("rules", None), ("ai", mods_api.Fix("disable", ids[:1])),
                 ("rules", mods_api.Fix("reorder", order, (), order)),
                 ("rules", mods_api.Fix("reorder", ids[1::-1])), ("rules", mods_api.Fix("reorder", ids[:2])),
                 ("rules", mods_api.Fix("redownload", ids[:1])))
        return tuple(mods_api.Finding("likely_issue", origin, ids[:8], SAYS[:200], SAYS * 3, fix, self.long_sources(), "deep")
                     for origin, fix in kinds)

    def long_answer(self, asked="deep"):
        """A Doctor or Deep check answer on eight mods, with everything in it as long as it can be."""
        mods = tuple(ModEntry(entry.id, LONG_WORD[:120] if n == 2 else entry.label) for n, entry in
                     enumerate(self.forty()[:8]))
        facts = tuple(mods_api.ModFacts(entry.id, entry.label, True, True, False, None, ()) for entry in mods)
        return mods, mods_api.DoctorResult("2026-12-24T12:00:00Z", "used", None, "likely_issue", SAYS * 4,
                                           self.long_findings(mods), facts, 3, asked=asked, partial=True)

    def sync_reads(self):
        for module in (mods_doctor, mods_builder):
            patcher = mock.patch.object(module, "read_later", lambda owner, key, work, done: done(work()))
            patcher.start()
            self.addCleanup(patcher.stop)

    def doctor_panel(self, asked):
        mods, result = self.long_answer(asked)
        subject = SimpleNamespace(name=LONG_LIST, mods=mods, map_id=None, where="list", can_edit=True, blocked="",
                                  shows_rows=True, show_row=lambda mod_id: True)
        panel = mods_doctor.DoctorPanel(subject, self.api, allowance=mods_ai.Allowance(), start=False)
        panel.answered(mods, True, asked == "deep", result, None)
        panel.say(f"Moved 5 mods. {LONG_WORD} now loads before {LONG_MOD}. {mods_doctor.STILL_THERE}", lambda: None)
        return panel

    def test_long_texts_in_the_doctor_and_a_deep_check(self):
        self.sync_reads()
        for asked in ("quick", "deep"):
            panel = self.view.ai.show(self.doctor_panel(asked), "Mods")
            self.walk.settle(0.05)
            self.walk.check(f"Mod Doctor, {asked}", self.view, [*self.walk.sizes, *WIDE_SIZES])
            self.assertEqual(len(panel.findChildren(mods_doctor.FindingCard)), 6)
        self.done()

    def test_long_texts_in_a_worlds_own_check_and_the_order_window(self):
        self.sync_reads()
        mods, result = self.long_answer()
        plans = [mods_ai.plan(mods_api.Fix("reorder", (), (), tuple(entry.id for entry in after)), mods)
                 for after in ((mods[-1], *mods[:-1]), mods[::-1])]

        def world():
            subject = SimpleNamespace(name=LONG_WORLD, mods=mods, map_id=None, where="world", can_edit=True, blocked="")
            dialog = mods_doctor.DoctorDialog(self.view, subject, self.api)
            dialog.panel.answered(mods, True, True, result, None)
            self.look_at(dialog)
        self.each_screen(world, *(lambda plan=plan: self.look_at(mods_doctor.FixDialog(self.view, plan, mods_ai.names(mods)))
                                  for plan in plans))
        self.done()

    def test_long_texts_in_the_builder(self):
        self.sync_reads()
        names = [entry.id for entry in self.forty()[:6]]
        picks = tuple(mods_api.Pick(mod_id, LONG_WORD[:200] if n == 1 else LONG_MOD, SAYS, 5 * 1024 ** 2, self.long_sources())
                      for n, mod_id in enumerate(names))
        pack = mods_api.Pack(LONG_WORD[:80], picks[:4], picks[4:])
        panel = mods_builder.BuilderPanel(self.api, allowance=mods_ai.Allowance(), details=lambda item: None,
                                          use=lambda saved: None, create=lambda name, entries: None)
        self.view.ai.show(panel, "Mods")
        panel.brief.hide()
        panel.work.show()
        panel.brief_line.setText(f"Ragnarok · {LONG_WORD[:200]}")
        panel.pack_name.setText(pack.name)
        panel.show_pack(pack)
        panel.show_warnings((mods_api.PackWarning("compatibility", SAYS[:200], SAYS, tuple(names)),
                             mods_api.PackWarning("other", ADDRESS[:200], SAYS, ())))
        panel.add_bubble(SAYS, mine=True)
        answer = mods_api.Answer(SAYS, (("point", SAYS), ("text", SAYS * 2), ("point", ADDRESS)), tuple(names), (), True)
        panel.add_answer(answer, (SAYS,), panel.pick_names(pack))
        panel.redraw()
        claims = tuple(mods_api.Claim(SAYS, self.long_sources()[start:], who)
                       for start, who in ((0, ""), (3, mods_api.COMMENT)))
        rows = [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)]
        for row in rows[:2]:
            row.show_research(mods_api.Research("mod", claims, False, "", False, 3))
            row.set_expanded(True, animate=False)
        for brief in panel.findChildren(mods_builder.Brief):
            brief.toggle()
        for side in ("chat", "pack"):
            panel.show_side(side)
            self.walk.settle(0.05)
            self.walk.check(f"The Builder's {side}", self.view, [*self.walk.sizes, *WIDE_SIZES])
        self.done()

    def test_the_mods_dialogs(self):
        view, toast = self.view, self.view.toast
        forty = self.forty()
        mine = self.api.save(name=LONG_LIST, mods=forty)
        full = self.api.save(name=LONG_LIST, mods=forty[2:20] + forty[:2], list_id=mine.id, expected_revision=1)
        rates = self.api.save(name=LONG_LIST, kind="settings", settings=boards.Settings(ini=RATES))
        lists = [SimpleNamespace(id=str(n), name=f"{LONG_LIST} {n}", mod_count=40, kind="mods", mine=True)
                 for n in range(30)]
        community = view.community.panel if hasattr(view.community, "panel") else view.community
        item = WorkshopItem(forty[0].id, LONG_MOD, requires=tuple(entry.id for entry in forty[1:9]))
        _made, screen = self.open_mine(name=LONG_LIST[:60], mods=forty)
        profile = ark_profiles.Profile(kind="world", name=LONG_WORLD, map_id="TheIsland",
                                       mods=tuple((entry.id, entry.label, True) for entry in forty),
                                       other=(("GameUserSettings.ini", "ServerSettings", "XPMultiplier", "2.0"),))
        named = {entry.id: entry.label for entry in forty}
        self.each_screen(*(lambda make=make: self.look_at(make()) for make in (
            lambda: mods_list.WhatChanged(view, view.model, full, 1, 2),
            lambda: mods_list.ConflictDialog(view, screen, 5),
            lambda: mods_dialogs.AddToList(view, lists),
            lambda: mods_community.PublishDialog(view, SimpleNamespace(publishable=lambda: tuple(lists)), toast),
            lambda: mods_community.ReportDialog(view, community.model, lists[0], toast),
            lambda: mods_community.ReviewDialog(view, community.model, lists[0], toast),
            lambda: mods_kinds.UseProfileInWorld(view, view.model, rates, toast, world_id=boards.WORLD),
            lambda: mods_browse.AddToWorld(view, view.model, item, toast),
            lambda: mods_browse.ImportCollection(view, None, lambda *a: None),
            lambda: mods_import.ImportPreview(view, profile, view.model, toast, lookup=lambda ids: named),
            lambda: collection_link.CollectionLink(view, [(e.id, e.label) for e in forty], None, None, None, None))))
        self.done()


def harness(case_type, test="run"):
    """Another test module's set-up (its fakes and the dialogs it builds), without its tests."""
    names = [name for name in dir(case_type) if name.startswith("test_")]
    return case_type(names[0] if test == "run" and names else test)


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class SmallDialogTests(DialogLook, test_ui.ScreenTests):
    """The dialogs outside the Mods page, each with the longest names a player can give."""

    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def setUp(self):
        self.enterContext(mock.patch("sharever_connect.platform.system_reduces_motion", return_value=True))
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.walk = Walk(QApplication.instance(), self.host)
        self.watch_dialogs()

    def borrow(self, case_type):
        case = harness(case_type)
        case_type.setUpClass()
        case.setUp()
        self.addCleanup(case.doCleanups)
        return case

    def kept(self, dialog):
        """A dialog looked at, then gone (this module's own: no window owns it)."""
        self.look_at(dialog)
        for timer in dialog.findChildren(QTimer):
            timer.stop()
        dialog.deleteLater()

    def done(self, *wanted):
        self.assertEqual(self.walk.found, [], f"{len(self.walk.found)}\n" + "\n".join(self.walk.found))
        self.assertEqual(sorted(set(wanted) - self.shown_dialogs), [], "these never opened")

    def test_the_windows_dialogs(self):
        from sharever_connect.social_qt import SocialModel
        from sharever_connect.views import common as V
        from sharever_connect.views.worlds import AccessDialog
        from sharever_connect.world_access import Access
        from tests.test_social import FakeClient, session
        social = SocialModel(FakeClient(), session(6))
        self.addCleanup(social.close)
        window = self.make(test_ui.IDLE, social=social)
        window.guide.close_guide()
        self.hosting.world_access = lambda _world: Access(max_players=10)
        world = replace(test_ui.WORLD_LIST[0], title=LONG_WORLD)
        worlds, friends = window.views[V.WORLDS], window.views[V.FRIENDS]
        from sharever_connect.views.worlds import DeleteWorldDialog
        self.each_screen(window.show_about, window.report_problem, window.ask_sign_out,
                         lambda: worlds.show_details(world), lambda: self.kept(DeleteWorldDialog(window, world)),
                         lambda: worlds.edit_access(world), lambda: worlds.show_backups(world),
                         friends.start_crew, friends.join_crew, friends.open_add_friend,
                         lambda: self.kept(AccessDialog(window, SimpleNamespace(title=LONG_WORLD, studio=False),
                                                        Access(max_players=10))))
        self.done("Dialog", "AccessDialog", "AddFriendDialog", "BackupsDialog", "DeleteWorldDialog", "DetailsDialog",
                  "JoinCrewDialog")

    def test_the_worlds_dialogs(self):
        from sharever_connect.ark_profiles import Library, Profile
        from sharever_connect.views.hosting import ServerLogDialog
        from sharever_connect.views.mods_import import ImportSource
        from sharever_connect.views.network import FirewallDialog
        from sharever_connect.views.profiles_view import LibraryDialog, PasteDialog
        from sharever_connect.views.send_save import SendSaveDialog
        from sharever_connect.views.shutdown import ShutdownAdapter, ShutdownCountdown
        from sharever_connect.views.world_menu import RenameDialog
        from sharever_connect.views.world_share import SetupDialog
        from sharever_connect.views.worlds import ModsDialog
        from tests import test_b27_delete_leave as leaving, test_shutdown_ui as shutdown
        leave = self.borrow(leaving.Rules)
        mods = [(entry["id"], entry["label"]) for entry in FORTY]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        library = Library(Path(folder.name))
        library.save(Profile(mods=((mods[0][0], LONG_MOD, True),)), "world", LONG_WORLD)
        hosting = mock.MagicMock()
        hosting.server_log.return_value = "[2026.12.24-12.00.00] Loading the map and forty mods for everybody\n" * 60

        def import_source():
            source = ImportSource(None)
            source.pick("paste")
            self.kept(source)

        self.each_screen(
            *(lambda index=index: self.kept(leave.dialogs()[index]) for index in range(5)),
            lambda: self.kept(RenameDialog(None, LONG_WORLD)), lambda: self.kept(SetupDialog(None, LONG_WORLD)),
            lambda: self.kept(ModsDialog(None, SimpleNamespace(title=LONG_WORLD), mods)),
            lambda: self.kept(ServerLogDialog(None, hosting)),
            lambda: self.kept(SendSaveDialog(None, SimpleNamespace(crew=None), WORLD, LONG_WORLD)),
            lambda: self.kept(FirewallDialog(None, lambda *a: None)), lambda: self.kept(PasteDialog(None)),
            lambda: self.kept(LibraryDialog(None, library, share=lambda *_words: None)), import_source,
            lambda: self.kept(ShutdownCountdown(None, ShutdownAdapter(shutdown.Engine()), 60)))
        self.done("RenameDialog", "LeaveDialog", "LeaveCrewDialog", "StayDialog", "DeleteWebDialog", "ModsDialog",
                  "ServerLogDialog", "SendSaveDialog", "FirewallDialog", "LibraryDialog", "ShutdownCountdown")

    def test_the_accounts_dialogs_removal_and_reports(self):
        from sharever_connect.views.removal import RemoveDialog
        from sharever_connect.views.mods_ready import StoreRoom
        from tests import (test_account_screen as account, test_mods_community as community, test_mods_ready as ready,
                           test_reports as reports, test_removal_ui as removal)
        rows = self.borrow(account.AccountScreenTests).rows
        composer = self.borrow(reports.ComposerTests)
        admin = self.borrow(community.AdminBase)
        from sharever_connect.views import mods_admin
        full = 10 * ready.GB
        self.each_screen(
            rows.change_name, rows.change_backup, rows.ask_delete, rows.manage_pcs, rows.ask_sign_out,
            lambda: self.kept(rows.manage_pcs().add_pc()), lambda: self.kept(composer.composer()),
            lambda: self.kept(RemoveDialog(None, removal.FakeJob(), at_risk=({"name": LONG_WORLD},))),
            lambda: self.kept(StoreRoom(None, ready.Room(full, full, (LONG_MOD, "Super Structures"), 2 * full, "D:",
                                                         20 * full))),
            lambda: self.kept(mods_admin.ReportedLists(None, admin.api, lambda *a: None)),
            lambda: self.kept(mods_admin.HideDialog(None, LONG_WORLD)),
            lambda: self.kept(mods_admin.BlockDialog(None, LONG_PERSON)))
        self.done("NameDialog", "BackupDialog", "DeleteDialog", "PCsDialog", "AddPcDialog", "SignOutDialog",
                  "ReportComposer", "RemoveDialog", "StoreRoom", "ReportedLists", "HideDialog", "BlockDialog")


if __name__ == "__main__":
    unittest.main()
