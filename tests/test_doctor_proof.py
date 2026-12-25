"""Every button of Mod Doctor, proven from the press to the server's ActiveMods line (24 Dec: "I don't believe it can
really fix the order").

The real widgets are pressed: a list's own page, a world's Mods and Settings tabs, New world. The site is a fake with
sharever.app's shapes that keeps what it is sent; the ActiveMods line is the one Connect's own host code writes from
it. BUTTONS names each button with its proof, and a test reads the buttons out of the code, so none is left out."""

import ast
import inspect
import random
import textwrap
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from sharever_connect import mods_ai, mods_api
from sharever_connect.mods_api import ModEntry
from sharever_connect.views import create_world, mod_sheet, mods_doctor, world_mods
from sharever_connect.views.unsaved import Guard
from sharever_connect.views.world_page import WorldPage
from tests import test_mods_boards, test_mods_lists_boards, test_mods_page   # by module: their tests stay theirs
from tests.fake_mods_server import FakeModsServer
from tests.test_load_order import active_line, host_configuration

APP = QApplication.instance() or QApplication([])
WORLD, OTHER = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8", "6f1c3f8e-0000-4000-8000-000000000001"
ORDER = ("839162288,899987403,2845758764,1681125667,2228125546,1315573129,2200048898,3530809979,1404697612,889745138,"
         "1999447172,1609138312,1428596566,2863707757,1814953878,761535755,690010917,821530042,2921970905,751991809,"
         "1591643730").split(",")
TITLES = {"839162288": "Primal Fear", "899987403": "Primal Fear Boss Expansion", "893735676": "ARK Eternal",
          "1681125667": "Primal Fear Extinction Expansion", "1404697612": "Awesome SpyGlass!",
          "889745138": "Awesome Teleporters!", "1999447172": "Super Structures", "1609138312": "Dino Storage v2",
          "1814953878": "Kraken’s Better Dinos"}
OFF = {"1404697612", "690010917"}   # on the list, switched off: they keep their place too
PRIMAL, BOSSES, ETERNAL, SPY, TELEPORTERS, SUPER = ("839162288", "899987403", "893735676", "1404697612", "889745138",
                                                    "1999447172")
# Each button of a finding -> the tests here that press it and look at what came of it.
BUTTONS = {
    "add": ("test_add_puts_the_missing_mod_above_the_first_that_needs_it", "test_add_turns_on_a_mod_that_is_there"),
    "remove": ("test_remove_takes_out_that_one_mod",),
    "disable": ("test_turn_off_keeps_the_mod_on_the_list_and_out_of_the_start",),
    "reorder": ("test_the_order_on_a_worlds_tab", "test_the_order_on_a_lists_page", "test_the_order_in_new_world"),
    "setting": ("test_open_setting_shows_that_setting_of_that_world",),
    "rollback": ("test_roll_back_puts_back_that_mods_kept_files",),
    "show_row": ("test_show_in_list_lights_the_mod_that_moves",),
    "again": ("test_check_again_gives_a_fix_that_works",),
}
# and the two of the page itself that belong to a fix
PANEL_BUTTONS = {"undo": "test_the_order_in_new_world", "retry": "test_a_check_that_fails_keeps_the_old_cards_off"}


def entry(mod_id, on=None):
    return ModEntry(mod_id, TITLES.get(mod_id, f"Mod {mod_id}"), mod_id not in OFF if on is None else on)


def scrambles():
    shuffled = list(ORDER)
    random.Random(24).shuffle(shuffled)
    one = [mod_id for mod_id in ORDER if mod_id != PRIMAL]
    one.insert(13, PRIMAL)
    return {"reversed": ORDER[::-1], "shuffled": shuffled, "one mod moved": one}


def ids(mods):
    return [mod_id for mod_id, _on in states(mods)]


def states(mods):
    """[(id, on), ...] of a stored, a sent or a shown list."""
    return [(item["id"], item.get("enabled", True)) if isinstance(item, dict) else
            (item[0], item[2]) if isinstance(item, tuple) else (item.id, item.enabled) for item in mods]


def finding(kind, mod_ids, title, fix_ids=None, origin="rules", **more):
    return {"label": "likely_issue", "origin": origin, "source": "rules" if origin == "rules" else "quick",
            "modIds": list(mod_ids), "title": title, "detail": "", "sources": [],
            "fix": {"kind": kind, "modIds": list(mod_ids if fix_ids is None else fix_ids), **more}}


class Site(FakeModsServer):
    """mods/* with findings that follow from the mods it is sent, as sharever.app's rules do, and two worlds."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.right = None          # the order the rules want
        self.with_order = True     # the order card carries fix.order
        self.problems = []         # (mods as sent, asked for AI) -> findings
        self.needs = {}            # id -> the ids it needs, in Steam's data
        self.kept = {world: {"worldId": world, "name": name, "mapId": "Ragnarok", "revision": 5, "role": "owner",
                             "canEdit": True, "settings": {"MaxPlayers": 10}, "mods": []}
                     for world, name in ((WORLD, "Ragnarok Trio"), (OTHER, "Another world"))}
        self.world_calls = []
        self.refuse_world = None

    def do_mods_doctor(self, body):
        reply = super().do_mods_doctor(body)
        if isinstance(reply, tuple):
            return reply
        mods = body["mods"]
        sent = ids(mods)
        reply["mods"] = [{"id": mod_id, "title": TITLES.get(mod_id), "found": True, "appMatches": True, "banned": False,
                          "updatedAt": None, "requires": list(self.needs.get(mod_id, ()))} for mod_id in sent]
        found = []
        want = [mod_id for mod_id in self.right or () if mod_id in sent]
        if self.right is not None and sent != want:
            moves = [move[0] for move in mods_ai.order_moves([entry(i) for i in sent], [entry(i) for i in want])]
            found.append(finding("reorder", moves, f"Load order: {len(moves)} mods should move", want,
                                 **({"order": want} if self.with_order else {})))
        for problem in self.problems:
            found += problem(mods, bool(body.get("ai")))
        reply["findings"] = found
        reply["label"] = found[0]["label"] if found else "no_known_issues"
        return reply

    def do_mods_lookup(self, body):
        """Steam's word on a mod to add: known by its title here, else not found."""
        return {"items": [{"id": mod_id, "title": TITLES.get(mod_id, ""), "found": mod_id in TITLES, "banned": False,
                           "appMatches": mod_id in TITLES, "requires": []} for mod_id in body["ids"]]}

    # The world calls, as SocialModel.call gives them to a page
    def call(self, path, body, then, action):
        self.world_calls.append((path, body))
        world = self.kept[body["worldId"]]
        if path == "worlds/get":
            then({**world, "mods": [dict(item) for item in world["mods"]]}, None, None)
        elif path == "worlds/update" and self.refuse_world:
            then(None, *self.refuse_world)
        elif path == "worlds/update" and body["expectedRevision"] != world["revision"]:
            then(None, "Someone else changed this world.", "stale_revision")
        elif path == "worlds/update":
            world.update({key: body[key] for key in ("mods", "settings") if key in body}, revision=world["revision"] + 1)
            then({"revision": world["revision"]}, None, None)
        else:
            then({}, None, None)
        return True


class Page(QWidget):
    """A world's page with the real tabs: WorldPage's own code opens them."""

    unsaved = Signal()
    show_tab, open_edit_tab, tab_waiting = WorldPage.show_tab, WorldPage.open_edit_tab, WorldPage.tab_waiting

    def __init__(self, ctx, call, toast, source):
        super().__init__()
        self.ctx, self.source_ = ctx, source
        self.guard = Guard(self)
        self.world_menu = SimpleNamespace(call=call, toast=toast, reload=lambda: None)
        self.settings_tab = self.mods_tab = self.people_tab = None
        self.tabs = SimpleNamespace(select=lambda key: None)
        self.body, self.panes = QStackedWidget(), {}
        QVBoxLayout(self).addWidget(self.body)
        for key in ("mods", "settings"):
            self.panes[key] = pane = QWidget()
            setattr(self, f"{key}_layout", QVBoxLayout(pane))
            self.body.addWidget(pane)

    def edit_source(self):
        return self.source_

    def local_world(self):
        return None

    worlds_view = local_world   # neither on this PC nor on a Worlds page

    def tell_running(self):
        """WorldPage tells its tabs whether the world runs; these tests say it themselves."""

    def is_live(self):
        return False

    def show_not_admin(self):
        """The line about ARK's admins stands on the real page's Overview."""

    def password_row(self, **_look):
        return None   # this PC doesn't host the world: neither its password nor its respawns are set here

    make_respawn_place = password_row


class Menu:
    """The world's menu, whose call and toast the tabs use (open_for_world_tab finds ``ctx`` through it)."""

    def __init__(self, ctx, site):
        self.ctx, self.site = ctx, site

    def call(self, *args):
        return self.site.call(*args)


class Proof(test_mods_lists_boards.Boards):
    def setUp(self):
        with mock.patch.object(test_mods_page, "FakeModsServer", Site):
            super().setUp()
        self.allowance = mods_ai.Allowance()
        self.opened, self.plans, self.waiting = [], [], None
        for patcher in (mock.patch.object(mods_doctor, "read_later", self.read),
                        mock.patch.object(mods_doctor, "ALLOWANCE", self.allowance),
                        mock.patch.object(mods_doctor.DoctorDialog, "exec", lambda dialog: self.opened.append(dialog)),
                        mock.patch.object(mods_doctor.FixDialog, "exec", lambda dialog: self.confirm_fix(dialog))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(mod_sheet._doctor.clear)

    def read(self, owner, key, work, done):
        """read_later at once; with ``waiting`` a list, a check's answer waits there."""
        if self.waiting is not None and key == "doctor":
            self.waiting.append(lambda: done(work()))
        else:
            done(work())

    # Pressing ------------------------------------------------------------------------------------------------
    def confirm_fix(self, dialog):
        """The preview, confirmed with its own button; one that is off stays unconfirmed."""
        self.plans.append(dialog.plan)
        self.addCleanup(dialog.deleteLater)
        QTest.mouseClick(dialog.confirm_button, Qt.MouseButton.LeftButton)
        return dialog.result()

    def press(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def found(self, panel):
        return [card for card in panel.cards if isinstance(card, mods_doctor.FindingCard)]

    def buttons(self, card):
        return {name for name in mods_doctor.CARD_BUTTONS if getattr(card, name, None) is not None}

    # The three places a Doctor stands ------------------------------------------------------------------------------
    def world(self, mods, status="stopped", updates=None, hosting=None):
        """(the world's Mods tab, its Doctor), opened with Check mods."""
        self.server.kept[WORLD]["mods"] = [item.to_json() for item in mods]
        self.ctx.host_updates, self.ctx.hosting = updates, hosting
        source = ("web", {"worldId": WORLD, "name": "Ragnarok Trio", "mapId": "Ragnarok", "status": status})
        page = self.page = Page(self.ctx, Menu(self.ctx, self.server).call, lambda *a: self.toasts.append(a[:2]), source)
        with mock.patch("sharever_connect.views.mods_host.attach_to"), \
                mock.patch("sharever_connect.views.mods_follow.attach_follow"):
            page.show_tab("mods")
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(page)
        self.scroll.resize(1000, 640)
        self.scroll.show()
        self.addCleanup(self.scroll.deleteLater)
        self.addCleanup(self.scroll.hide)
        self.press(page.mods_tab.doctor)
        self.addCleanup(self.opened[-1].deleteLater)
        return page.mods_tab, self.opened[-1].panel

    def list_page(self, mods, name="Friday pack"):
        """(the saved list, its page, its Doctor), opened with Check list."""
        made = self.api.save(name=name, mods=list(mods))
        self.view.show_tab("mine")
        self.view.model.reload(("mine",))
        next(card for card in self.cards("mine") if card.item.id == made.id).more("Open")
        screen = self.view.screen
        self.press(screen.tool_buttons["Check list"])
        return made, screen, self.view.ai.screen.panel

    def new_world(self, mods):
        """(New world at its Mods, its Doctor), opened with Check mods."""
        from tests.test_create_world import FakeSocial, Harness, discard
        view = Harness(FakeSocial()).view
        self.addCleanup(discard, view)
        view.show_part("play")
        view.mod_picker.set_mods(tuple((item.id, item.label, item.enabled) for item in mods))
        with mock.patch.object(mods_doctor, "api_for", lambda ctx: self.api):
            self.press(view.check_button)
        self.addCleanup(self.opened[-1].deleteLater)
        return view, self.opened[-1].panel

    def stored(self):
        return self.server.kept[WORLD]["mods"]

    def start_line(self, mods=None):
        """The ActiveMods ids Connect's host code writes for a world with ``mods`` (the site's own world)."""
        return active_line(host_configuration(self.stored() if mods is None else mods).documents[0])

    def picker_rows(self, picker):
        return [card.mod_id for card in picker.rows.order]
    def list_rows(self, screen):
        return [card.mod_id for card in screen.board.order]


class EveryButton(Proof):
    def test_no_button_is_left_out(self):
        """The buttons as the code has them: the kinds of fix with a button, and every button a card makes."""
        self.assertEqual({kind for kind in BUTTONS if kind in mods_api.FIX_KINDS}, {*mods_ai.FIX_BUTTON, "setting"})
        tree = ast.parse(textwrap.dedent(inspect.getsource(mods_doctor.FindingCard)))
        made = {target.attr for node in ast.walk(tree) if isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Call) and getattr(node.value.func, "id", "") in ("tool", "button")
                for target in node.targets if isinstance(target, ast.Attribute)}
        self.assertEqual(made, {"fix", *(key for key in BUTTONS if key not in mods_ai.FIX_BUTTON)})
        self.assertEqual(made, set(mods_doctor.CARD_BUTTONS), "and each of them is off on an old card")
        tests = {name for case in (EveryButton, TheOrder, OldCards) for name in vars(case)}
        for names in (*BUTTONS.values(), PANEL_BUTTONS.values()):
            self.assertLessEqual(set(names), tests)

    def test_a_kind_connect_cant_do_has_words_and_no_button(self):
        self.server.problems = [lambda mods, ai: [finding("redownload", [PRIMAL], "Its files are damaged"),
                                                  finding("none", [PRIMAL], "Read its page first")]]
        _tab, panel = self.world([entry(PRIMAL), entry(SPY)])
        first, second = self.found(panel)
        self.assertEqual((self.buttons(first), self.buttons(second)), (set(), set()))
        self.assertEqual(first.note.text(), mods_ai.GET_AGAIN)
        self.assertIsNone(second.note)

    # A missing mod ------------------------------------------------------------------------------------------------
    def missing(self, mods, _ai):
        """One card for every mod that needs the same missing one: those mods first, then the missing one."""
        on = [item["id"] for item in mods if item["enabled"]]
        need = [mod_id for mod_id in on if mod_id in (PRIMAL, BOSSES)]
        return [finding("add", [*need, ETERNAL], f"{len(need)} mods need ARK Eternal", [ETERNAL])] \
            if need and ETERNAL not in on else []

    def test_add_puts_the_missing_mod_above_the_first_that_needs_it(self):
        for needs in ({PRIMAL: (ETERNAL,), BOSSES: (ETERNAL,)}, {}):   # {}: only the card says who needs it
            with self.subTest(needs):
                self.server.problems, self.server.needs = [self.missing], needs
                tab, panel = self.world([entry(TELEPORTERS), entry(BOSSES), entry(PRIMAL), entry(SPY)])
                self.press(self.found(panel)[0].fix)
                want = [(TELEPORTERS, True), (ETERNAL, True), (BOSSES, True), (PRIMAL, True), (SPY, False)]
                self.assertEqual(states(tab.picker.value()), want)
                self.assertEqual(self.found(panel), [], "the new check finds nothing")
                self.assertIn("Added ARK Eternal. It loads before Primal Fear Boss Expansion.", panel.outcome.text())
                self.press(tab.save)
                self.assertEqual(states(self.stored()), want)
                self.assertEqual(self.start_line(), [TELEPORTERS, ETERNAL, BOSSES, PRIMAL])

    def test_add_turns_on_a_mod_that_is_there(self):
        self.server.problems = [self.missing]
        made, screen, panel = self.list_page([ModEntry(ETERNAL, "ARK Eternal", False), entry(PRIMAL)])
        self.press(self.found(panel)[0].fix)
        self.assertEqual(states(self.server.lists[made.id]["mods"]), [(ETERNAL, True), (PRIMAL, True)])
        self.assertEqual(states(screen.draft), [(ETERNAL, True), (PRIMAL, True)])
        self.assertEqual(self.found(panel), [])
        self.assertEqual(panel.outcome.text(), "Turned on ARK Eternal. Saved to the list.")

    def test_a_mod_steam_doesnt_know_is_never_added(self):
        self.server.problems = [lambda mods, ai: [finding("add", [PRIMAL, "99999999"], "Needs another mod", ["99999999"])]]
        tab, panel = self.world([entry(PRIMAL)])
        self.press(self.found(panel)[0].fix)
        self.assertTrue(self.plans[-1].blocked)
        self.assertEqual(ids(tab.picker.value()), [PRIMAL])
        self.assertTrue(panel.outcome_row.isHidden(), "nothing is said to have changed")

    def test_the_ai_never_adds_or_orders(self):
        self.server.problems = [lambda mods, ai: [
            finding("add", [PRIMAL, ETERNAL], "Needs ARK Eternal", [ETERNAL], "ai"),
            finding("reorder", [SPY], "SpyGlass first", [SPY, PRIMAL], "ai", order=[SPY, PRIMAL])] if ai else []]
        _tab, panel = self.world([entry(PRIMAL), entry(SPY)])
        self.press(panel.ai_button)
        self.assertEqual([self.buttons(card) for card in self.found(panel)], [set(), set()])
        for card in self.found(panel):
            self.assertFalse(panel.open_fix(card.finding))
        self.assertEqual(self.plans, [])

    # One too many, and off for now -----------------------------------------------------------------------------------
    def test_remove_takes_out_that_one_mod(self):
        """Two mods that do the same: the second goes, every other one stays where it was."""
        double = "1591643730"
        self.server.problems = [lambda mods, ai: [finding("remove", [TELEPORTERS, double], "Two mods do the same",
                                                          [double])] if {TELEPORTERS, double} <= set(ids(mods)) else []]
        tab, panel = self.world([entry(mod_id) for mod_id in ORDER])
        self.press(self.found(panel)[0].fix)
        self.press(tab.save)
        self.assertEqual(states(self.stored()), [(mod_id, mod_id not in OFF) for mod_id in ORDER if mod_id != double])
        self.assertEqual(self.start_line(), [mod_id for mod_id in ORDER if mod_id not in OFF | {double}])
        self.assertEqual(self.found(panel), [])
        self.assertTrue(panel.outcome.text().startswith("Removed Mod 1591643730."), panel.outcome.text())
        self.assertNotIn("Moved", panel.outcome.text())

    def test_removing_the_last_mod_leaves_no_old_card(self):
        self.server.problems = [lambda mods, ai: [finding("remove", [SPY], "Banned from the Workshop")]]
        tab, panel = self.world([entry(SPY, True)])
        self.press(self.found(panel)[0].fix)
        self.assertEqual((tab.picker.value(), panel.cards), ((), []))
        self.assertTrue(panel.outcome.text().startswith("Removed Awesome SpyGlass!."), panel.outcome.text())

    def clash(self, mods, _ai):
        return [finding("disable", [TELEPORTERS], "It stops the server")] if (TELEPORTERS, True) in states(mods) else []

    def test_turn_off_keeps_the_mod_on_the_list_and_out_of_the_start(self):
        self.server.problems = [self.clash]
        tab, panel = self.world([entry(PRIMAL), entry(TELEPORTERS), entry(SUPER)])
        self.press(self.found(panel)[0].fix)
        self.press(tab.save)
        self.assertEqual(states(self.stored()), [(PRIMAL, True), (TELEPORTERS, False), (SUPER, True)])
        self.assertEqual(self.start_line(), [PRIMAL, SUPER])
        self.assertEqual(self.found(panel), [])
        self.assertIn("Turned off Awesome Teleporters!.", panel.outcome.text())

    def test_a_mod_that_another_one_needs_stays(self):
        for kind in ("remove", "disable"):
            self.server.problems = [lambda mods, ai, kind=kind: [finding(kind, [PRIMAL], "It stops the server")]]
            self.server.needs = {BOSSES: (PRIMAL,)}
            _tab, panel = self.world([entry(PRIMAL), entry(BOSSES)])
            card, = self.found(panel)
            self.assertEqual(self.buttons(card), set(), kind)
            self.assertEqual(card.note.text(), mods_ai.NEEDED.format(who="Primal Fear Boss Expansion"))
            _tab, panel = self.world([entry(PRIMAL), entry(BOSSES, False)])
            self.assertEqual(self.buttons(self.found(panel)[0]), {"fix"}, "one that is off needs nothing")

    # A setting -------------------------------------------------------------------------------------------------------
    def test_open_setting_shows_that_setting_of_that_world(self):
        self.server.problems = [lambda mods, ai: [finding("setting", [PRIMAL], "Too few players for this mod", [],
                                                          settingKeys=["MaxPlayers"])]]
        _tab, panel = self.world([entry(PRIMAL), entry(SPY)])
        card, = self.found(panel)
        self.assertEqual(self.buttons(card), {"setting"})
        self.server.world_calls.clear()
        self.press(card.setting)
        page, settings = self.page, self.page.settings_tab
        self.assertEqual(self.opened[-1].result(), QDialog.DialogCode.Accepted, "the Doctor is out of the way")
        self.assertIs(page.body.currentWidget(), page.panes["settings"])
        self.assertEqual({body["worldId"] for _path, body in self.server.world_calls}, {WORLD}, "the right world")
        row = settings.rows["MaxPlayers"]
        self.assertTrue(settings.found.isAncestorOf(row), "in a list of its own")
        self.assertTrue(row.property("lit"), "and the setting is marked")
        until, view = time.perf_counter() + 1.5, self.scroll.viewport()

        def in_view():
            top = row.mapTo(view, QPoint(0, 0)).y()
            return row.isVisible() and 0 <= top and top + row.height() <= view.height()

        while not in_view() and time.perf_counter() < until:
            APP.processEvents()
        self.assertTrue(in_view(), "and scrolled to")
        self.assertEqual(settings.edits, {}, "nothing is changed by looking")

    def test_a_setting_the_editor_doesnt_have_has_words_and_no_button(self):
        for key in ("SomeModOnlySetting", "ServerAdminPassword"):
            self.server.problems = [lambda mods, ai, key=key: [finding("setting", [PRIMAL], "A setting", [],
                                                                       settingKeys=[key])]]
            _tab, panel = self.world([entry(PRIMAL)])
            card, = self.found(panel)
            self.assertEqual(self.buttons(card), set(), key)
            self.assertEqual(card.note.text(), mods_ai.NOT_IN_EDITOR)

    # The other buttons -------------------------------------------------------------------------------------------------
    def test_roll_back_puts_back_that_mods_kept_files(self):
        """The press reaches the world's updates with that mod and the kept version; test_host_updates proves on real
        files what they do with it."""
        self.server.problems = [lambda mods, ai: [finding("none", [PRIMAL], "Its update broke it")]]
        for running in (False, True):
            updates = test_mods_boards.FakeUpdates(running=running)
            tab, panel = self.world([entry(PRIMAL), entry(SPY)], updates=updates)
            self.press(self.found(panel)[0].rollback)
            self.assertEqual(updates.rolled, [] if running else [(WORLD, {PRIMAL: "100"})], "never while it runs")
            self.assertEqual(ids(tab.picker.value()), [PRIMAL, SPY])

    def test_a_roll_back_that_cant_start_says_so(self):
        self.server.problems = [lambda mods, ai: [finding("none", [PRIMAL], "Its update broke it")]]
        updates = test_mods_boards.FakeUpdates()
        updates.roll_back_to = lambda *_: False
        _tab, panel = self.world([entry(PRIMAL)], updates=updates)
        self.press(self.found(panel)[0].rollback)
        self.assertTrue(panel.outcome.text().startswith("Nothing was changed. The roll back can’t start now."))

    def test_show_in_list_lights_the_mod_that_moves(self):
        self.server.right = ORDER
        one = scrambles()["one mod moved"]
        _made, screen, panel = self.list_page([entry(mod_id) for mod_id in one])
        self.press(self.found(panel)[0].show_row)
        self.assertEqual(screen.lit, PRIMAL)
        self.assertEqual(ids(screen.draft), one, "nothing moved by looking")

    def test_check_again_gives_a_fix_that_works(self):
        self.server.right, self.server.with_order = ORDER, False
        tab, panel = self.world([entry(mod_id) for mod_id in ORDER[::-1]])
        card, = self.found(panel)
        self.assertEqual(self.buttons(card), {"again"}, "without an order there is only Check again")
        self.server.with_order = True
        self.press(card.again)
        self.assertEqual([body["ai"] for path, body in self.server.calls if path == "mods/doctor"], [False, False])
        self.press(self.found(panel)[0].fix)
        self.assertEqual(ids(tab.picker.value()), ORDER)


class TheOrder(Proof):
    """21 mods, two of them switched off, brought into fix.order from three scrambles."""

    def setUp(self):
        super().setUp()
        self.server.right = ORDER
        self.want = [(mod_id, mod_id not in OFF) for mod_id in ORDER]
        self.active = [mod_id for mod_id in ORDER if mod_id not in OFF]

    def one_card(self, panel):
        card, = self.found(panel)
        self.assertTrue(card.title.text().startswith("Load order: "), card.title.text())
        self.assertEqual(card.fix.text(), "Fix the order…")
        return card

    def test_the_order_on_a_worlds_tab(self):
        for name, scrambled in scrambles().items():
            with self.subTest(name):
                other = dict(self.server.kept[OTHER])
                tab, panel = self.world([entry(mod_id) for mod_id in scrambled])
                self.assertEqual(self.start_line(), [mod_id for mod_id in scrambled if mod_id not in OFF])
                self.press(self.one_card(panel).fix)
                self.assertEqual(states(tab.picker.value()), self.want)
                self.assertEqual(self.picker_rows(tab.picker), ORDER, "the rows on screen")
                self.assertEqual(self.found(panel), [], "the new check finds nothing")
                self.assertEqual(ids(self.stored()), list(scrambled), "nothing is saved before Save changes")
                self.assertIn("Not saved yet: press Save changes under Mods.", panel.outcome.text())
                self.assertEqual(tab.changes.text(), "Changes not saved yet")
                self.press(tab.save)
                sent = [body for path, body in self.server.world_calls if path == "worlds/update"][-1]
                self.assertEqual((sent["worldId"], states(sent["mods"])), (WORLD, self.want))
                self.assertEqual(states(self.stored()), self.want)
                self.assertEqual(self.start_line(), self.active, "what the server starts with")
                self.assertEqual(self.server.kept[OTHER], other, "the other world is as it was")
                self.press(tab.doctor)
                self.assertEqual(self.found(self.opened[-1].panel), [], "also when it is opened again")

    def test_the_order_on_a_lists_page(self):
        for name, scrambled in scrambles().items():
            with self.subTest(name):
                made, screen, panel = self.list_page([entry(mod_id) for mod_id in scrambled], name)
                self.press(self.one_card(panel).fix)
                self.assertEqual(states(self.server.lists[made.id]["mods"]), self.want, "the saved list")
                self.assertEqual(self.found(panel), [])
                self.assertTrue(panel.outcome.text().endswith("Saved to the list."), panel.outcome.text())
                self.view.ai.close()
                self.assertEqual(states(screen.draft), self.want, "Back shows the new order, not the one before")
                self.assertEqual(self.list_rows(screen), ORDER)
                self.assertFalse(screen.dirty())
                self.assertEqual(screen.full.revision, self.server.lists[made.id]["revision"], "the next save fits")
                done, failed = [], []
                self.view.model.use_in_world(test_mods_page.WORLD, screen.full, "follow", done.append, failed.append)
                self.assertEqual(failed, [])
                self.assertEqual(states(self.site.mods), self.want, "a world that uses the list gets it")
                self.assertEqual(self.start_line(self.site.mods), self.active, "and its server starts with it")
                self.press(screen.tool_buttons["Check list"])
                self.assertEqual(self.found(self.view.ai.screen.panel), [])
                self.view.ai.close()
                self.view.close_list()

    def test_what_else_is_not_saved_on_the_lists_page_stays(self):
        made, screen, panel = self.list_page([entry(mod_id) for mod_id in ORDER[::-1]])
        screen.description.setPlainText("For Friday")
        self.press(self.one_card(panel).fix)
        self.view.ai.close()
        self.assertEqual((ids(screen.draft), screen.description_now()), (ORDER, "For Friday"))
        self.assertTrue(screen.dirty())
        screen.save_changes()
        self.assertEqual(self.server.lists[made.id]["description"], "For Friday")
        self.assertEqual(ids(self.server.lists[made.id]["mods"]), ORDER, "and saving it keeps the new order")

    def test_the_order_in_new_world(self):
        for name, scrambled in scrambles().items():
            with self.subTest(name):
                view, panel = self.new_world([entry(mod_id) for mod_id in scrambled])
                self.press(self.one_card(panel).fix)
                self.assertEqual(self.picker_rows(view.mod_picker), ORDER)
                body = create_world.request_body(view.draft)
                self.assertEqual(states(body["mods"]), self.want, "what worlds/create sends")
                self.assertEqual(self.start_line(body["mods"]), self.active)
                self.assertEqual(self.found(panel), [])
                self.press(panel.undo)
                self.assertEqual(states(view.mod_picker.value()), [(i, i not in OFF) for i in scrambled],
                                 "Undo puts it all back")
                self.assertTrue(self.one_card(panel).fix.isEnabled(), "and the check finds it again")
                self.assertEqual(panel.outcome.text(), mods_doctor.UNDONE)
                self.assertTrue(panel.undo.isHidden())

    def test_a_running_world_says_from_when_it_counts(self):
        tab, panel = self.world([entry(mod_id) for mod_id in ORDER[::-1]], status="running")
        self.press(self.one_card(panel).fix)
        self.assertIn("next start", dict(self.plans[-1].rows)["When"])
        self.assertTrue(panel.outcome.text().endswith("The world is running, so it counts from its next start."))
        self.press(tab.save)
        self.assertEqual(self.toasts[-1][0], "Mods saved")
        self.assertIn(world_mods.APPLIES, self.toasts[-1][1])

    def test_the_line_names_what_moved(self):
        tab, panel = self.world([entry(mod_id) for mod_id in scrambles()["one mod moved"]])
        self.press(self.one_card(panel).fix)
        self.assertTrue(panel.outcome.text().startswith(
            "Moved 1 mod. Primal Fear now loads before Primal Fear Boss Expansion."), panel.outcome.text())
        self.assertTrue(panel.undo.isHidden(), "a world's tab has Discard, not Undo")
        self.press(tab.discard)
        self.assertEqual(ids(tab.picker.value()), scrambles()["one mod moved"])


class OldCards(Proof):
    """A card made for the mods as they were is never done to the mods as they are."""

    def two(self, mods, ai):
        cards = [finding("remove", [SPY], "Banned from the Workshop")] if SPY in ids(mods) else []
        return cards + EveryButton.clash(self, mods, ai)

    def opened_with_two(self):
        self.server.problems = [self.two]
        tab, panel = self.world([entry(PRIMAL), entry(TELEPORTERS), entry(SPY, True)])
        return tab, panel, self.found(panel)

    def test_a_second_old_card_does_nothing_until_the_new_check_answers(self):
        tab, panel, (first, second) = self.opened_with_two()
        self.waiting = []
        self.press(first.fix)
        self.assertEqual(ids(tab.picker.value()), [PRIMAL, TELEPORTERS])
        self.assertEqual(len(self.waiting), 1, "the free check went out by itself")
        now = tab.picker.value()
        for card in (first, second, *self.found(panel)):   # the pressed cards, and the ones drawn since
            for name in self.buttons(card):
                QTest.mouseClick(getattr(card, name), Qt.MouseButton.LeftButton)
            self.assertFalse(panel.open_fix(card.finding))
            self.assertFalse(panel.show_fix(card.finding))
        for card in self.found(panel):
            self.assertFalse([name for name in self.buttons(card) if getattr(card, name).isEnabled()])
        self.assertEqual((tab.picker.value(), len(self.plans)), (now, 1), "nothing opened, nothing changed")
        answer, self.waiting = self.waiting[0], None
        answer()
        self.assertIs([body for path, body in self.server.calls if path == "mods/doctor"][-1]["ai"], False)
        card, = self.found(panel)
        self.press(card.fix)
        self.assertEqual(states(tab.picker.value()), [(PRIMAL, True), (TELEPORTERS, False)], "the new card works")

    def test_a_check_that_fails_keeps_the_old_cards_off(self):
        tab, panel, (first, _second) = self.opened_with_two()
        self.server.fail["mods/doctor"] = (500, {"error": "server_error"})
        self.press(first.fix)
        self.assertTrue(panel.outcome.text().endswith(mods_doctor.NOT_LOOKED), panel.outcome.text())
        self.assertFalse(panel.status.isHidden())
        self.assertFalse(any(getattr(card, name).isEnabled() for card in self.found(panel) for name in self.buttons(card)))
        self.assertEqual((panel.retry.text(), panel.retry.isHidden()), ("Check again", False))
        self.press(panel.retry)
        self.assertIs([body for path, body in self.server.calls if path == "mods/doctor"][-1]["ai"], False)
        self.assertTrue(panel.retry.isHidden())
        self.assertNotIn(mods_doctor.NOT_LOOKED, panel.outcome.text())
        self.assertIn("Removed Awesome SpyGlass!.", panel.outcome.text())
        card, = self.found(panel)
        self.assertTrue(card.fix.isEnabled())

    def test_a_free_check_never_makes_what_the_ai_found_vanish(self):
        """It can't see what the AI saw: the other findings stay, but they were made for the mods as they were."""
        self.server.problems = [lambda mods, ai: [
            finding("disable", [TELEPORTERS], "It stops the server", origin="ai"),
            finding("remove", [SPY], "Its page says it is broken", origin="ai")] if ai else []]
        tab, panel = self.world([entry(PRIMAL), entry(TELEPORTERS), entry(SPY, True)])
        self.press(panel.ai_button)
        self.press(self.found(panel)[0].fix)
        self.assertTrue(panel.outcome.text().endswith(mods_doctor.ONLY_AI), panel.outcome.text())
        card, = self.found(panel)
        self.assertEqual((card.finding.title, self.buttons(card)), ("Its page says it is broken", set()))
        self.assertEqual(card.note.text(), mods_ai.OLDER)
        self.press(panel.ai_button)
        self.assertTrue(panel.outcome.text().endswith(mods_doctor.STILL_THERE), "asked again, the AI still says it")
        self.press(self.found(panel)[1].fix)
        self.assertEqual(states(tab.picker.value()), [(PRIMAL, True), (TELEPORTERS, False)])


class NeverSaidToBeFixed(Proof):
    """Refused, half done, or found again: said plainly."""

    def setUp(self):
        super().setUp()
        self.server.right = ORDER

    def test_a_save_the_site_refuses_changes_nothing_and_says_so(self):
        for status, answer in ((500, {"error": "server_error"}), (403, {"error": "forbidden"}),
                               (409, {"error": "conflict", "revision": 7})):
            with self.subTest(status):
                made, screen, panel = self.list_page([entry(mod_id) for mod_id in ORDER[::-1]], f"Pack {status}")
                self.server.fail["modlists/save"] = (status, answer)
                self.press(self.found(panel)[0].fix)
                self.assertEqual(ids(self.server.lists[made.id]["mods"]), ORDER[::-1])
                self.assertTrue(panel.outcome.text().startswith("Nothing was changed. "), panel.outcome.text())
                self.assertEqual(self.toasts[-1][0], "Nothing was changed")
                self.assertTrue(self.found(panel)[0].fix.isEnabled(), "the finding is still there, with its fix")
                self.view.ai.close()
                self.assertEqual(ids(screen.draft), ORDER[::-1])
                self.view.close_list()

    def test_a_world_that_isnt_saved_still_says_so(self):
        self.server.refuse_world = ("Connect couldn’t reach Sharever.", "network")
        tab, panel = self.world([entry(mod_id) for mod_id in ORDER[::-1]])
        self.press(self.found(panel)[0].fix)
        self.press(tab.save)
        self.assertEqual(self.toasts[-1][0], "Mods weren’t saved")
        self.assertEqual(tab.changes.text(), "Changes not saved yet")
        self.assertEqual(ids(self.stored()), ORDER[::-1])

    def test_a_list_that_comes_back_different_is_not_called_done(self):
        real = self.server.do_modlists_save
        self.server.do_modlists_save = lambda body: real({**body, "mods": body["mods"][:-1]} if body.get("id") else body)
        _made, _screen, panel = self.list_page([entry(mod_id) for mod_id in ORDER[::-1]])
        self.press(self.found(panel)[0].fix)
        self.assertIn("Removed Mod 1591643730.", panel.outcome.text(), "what really happened")
        self.assertIn(mods_doctor.NOT_WHOLE, panel.outcome.text())
        self.assertEqual(self.toasts[-1][0], "Not all of it was changed")

    def test_a_problem_the_next_check_still_finds_is_not_called_solved(self):
        self.server.right = None
        self.server.problems = [lambda mods, ai: [finding("add", [PRIMAL, ETERNAL], "Something is missing", [ETERNAL])]]
        _tab, panel = self.world([entry(PRIMAL)])
        self.press(self.found(panel)[0].fix)
        self.assertTrue(panel.outcome.text().endswith(mods_doctor.STILL_THERE), panel.outcome.text())
        card, = self.found(panel)
        self.assertEqual((self.buttons(card), card.note.text()), (set(), mods_ai.ALREADY), "the same again does nothing")

    def own_save(self, updates, hosting, status="running"):
        """Awesome SpyGlass! keeps data in a save of its own: the world is saved before it is turned off."""
        self.server.right = None
        self.server.problems = [lambda mods, ai: [finding("disable", [SPY], "It stops the server")]
                                if (SPY, True) in states(mods) else []]
        tab, panel = self.world([entry(PRIMAL), entry(SPY, True)], status, updates, hosting)
        self.press(self.found(panel)[0].fix)
        return tab, panel

    def test_a_world_that_cant_be_saved_first_keeps_its_mod_on(self):
        tab, panel = self.own_save(test_mods_boards.FakeUpdates(running=True), SimpleNamespace(save=lambda: False))
        self.assertEqual(states(tab.picker.value()), [(PRIMAL, True), (SPY, True)])
        self.assertEqual(panel.outcome.text(), f"Nothing was changed. {mods_ai.SAVE_FAILED}")

    def test_a_world_on_another_pc_is_never_said_to_be_saved(self):
        self.own_save(None, None)
        self.assertEqual(self.plans[-1].rows[0], ("First", mods_ai.SAVE_FIRST_ELSEWHERE))
        self.assertEqual(self.plans[-1].confirm, "Turn off")


class TheWords(unittest.TestCase):
    def test_what_changed_in_one_line(self):
        mods = tuple(entry(mod_id, True) for mod_id in ORDER[:4])
        known = {**mods_ai.names(mods), ETERNAL: "ARK Eternal"}
        for after, words in ((mods, ""), (mods[1:], "Removed Primal Fear."),
                             (mods + (ModEntry(ETERNAL, "ARK Eternal"),), "Added ARK Eternal. It loads last."),
                             (mods[1:] + mods[:1], "Moved 1 mod. Primal Fear now loads last."),
                             (mods[2:] + mods[:2], "Moved 2 mods. Primal Fear now loads before Primal Fear Boss Expansion.")):
            self.assertEqual(mods_ai.change_words(mods, after, known, (PRIMAL,)), words)

    def test_the_words_are_plain(self):
        for words in (mods_ai.GET_AGAIN, mods_ai.ALREADY, mods_ai.NEEDED, mods_ai.OLDER, mods_ai.SAVE_FAILED,
                      mods_ai.SAVE_FIRST_ELSEWHERE, mods_doctor.STILL_THERE, mods_doctor.ONLY_AI, mods_doctor.NOT_LOOKED,
                      mods_doctor.NOT_WHOLE, mods_doctor.UNDONE, mods_doctor.NOT_SAVED, mods_doctor.NEXT_START,
                      mods_doctor.RUNS_NOW):
            self.assertGreater(len(words.split()), 4, "something is really said")
            self.assertNotRegex(words, r"(?i)\b(we|us|our|I)\b")


if __name__ == "__main__":
    unittest.main()
