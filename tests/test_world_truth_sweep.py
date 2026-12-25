"""A world this PC once started, whose record here is old in every way (24 Dec). Nothing Connect shows of it may say
an old value: its card, every tab of its page, Home, the tray, search, its menus, dialogs, toasts and notices."""

import re
import time
import types
from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QScrollArea, QWidget

from sharever_connect.ark_hosting import Phase
from sharever_connect.ark_join import JoinTarget
from sharever_connect.ark_worlds import World
from sharever_connect.components import Dialog
from sharever_connect.hosting_panel import HostingJobs
from sharever_connect.views.card_facts import CardLine
from sharever_connect.views.common import HOME, HOSTING, WORLDS
from sharever_connect.views.world_overview import Overview
from sharever_connect.world_access import Access
from tests import test_start_state, test_ui
from tests.test_social import WORLD, WORLD_KEY
from tests.test_start_state import SECOND

MODS = ("731604991", "793605978", "1404697612")
SITE = {"worldId": WORLD, "name": "Fresh Harbor", "mapId": "Ragnarok", "status": "stopped", "role": "owner",
        "hostDeviceId": "me", "hostIsThisDevice": True, "hostName": "TEST-PC", "revision": 9, "modsCount": 3,
        "maxPlayers": 12, "pve": True, "passwordProtected": False, "crewId": "c1", "crewName": "Night Raiders",
        "createdAt": "2026-11-02T10:00:00Z"}
FULL = {"worldId": WORLD, "name": "Fresh Harbor", "mapId": "Ragnarok", "revision": 9, "canEdit": True, "role": "owner",
        "settings": {"MaxPlayers": 12, "serverPVE": True},
        "mods": [{"id": number, "label": f"Fresh mod {number}", "enabled": True} for number in MODS]}
RECORD = World(WORLD_KEY, "Zzoldmap_P", "Zzold Name", "x", True, studio=True, managed_epoch=1, session_name="Zzold Name")
# 6 March 2001 is the folder's date, 63 the limit, 999111999 the mod last put in place here.
OLD = re.compile(r"Zzold|999111999|\b63\b|2001|\b1 mod\b|password:? on\b|Play style: PvP|· PvP|29 min", re.I)


def texts(root):
    """Everything ``root`` and what is in it says: words, tooltips, names for screen readers, menus' lines."""
    found = []
    for widget in (root, *root.findChildren(QWidget)):
        for name in ("text", "title", "placeholderText", "currentText", "toPlainText", "toolTip", "accessibleName",
                     "accessibleDescription", "windowTitle"):
            read = getattr(widget, name, None)
            try:
                value = read() if callable(read) else ""
            except TypeError:
                continue
            if isinstance(value, str) and value:
                found.append(value)
        menu = getattr(widget, "popup_menu", None)
        for action in menu.actions() if menu is not None else ():
            found += [action.text(), action.toolTip()]
    return found


class SweepTests(test_start_state.StartStateTests):
    locals().update({n: None for n in dir(test_start_state.StartStateTests) if n.startswith("test_")})

    def begin(self, listed=(SITE, SECOND)):
        self.open(listed)
        self.site.go.set()
        self.site.answers["worlds/get"] = dict(FULL)
        hosting = self.hosting
        record = {WORLD_KEY: RECORD}
        hosting.engine = SimpleNamespace(worlds=record, run=None, web_deleted=lambda world_id: False,
                                         available_maps=lambda *args: ("Ragnarok",), protection=None)

        def take_names(names):
            record.update({key: replace(record[key], title=name) for key, name in names.items()})

        hosting.engine.take_names = take_names
        hosting.world_mods = lambda world: [("999111999", "Zzold Mod")]
        hosting.play_style = lambda world: (world.key != WORLD_KEY, True, True)
        hosting.web_max_players = lambda world: 63
        hosting.access = Access("Raptor-42")
        hosting.world_access = lambda world: hosting.access
        hosting.world_facts = lambda world: {"created": time.mktime((2001, 3, 6, 9, 0, 0, 0, 0, -1)),
                                             "saved": time.time() - 600, "size": 34_000_000, "backups": 2}
        hosting.delete_world = MagicMock(return_value=True)
        # HostingJobs' own way with names, over this stand-in's record.
        hosting.closed, hosting._new_names, hosting._naming, hosting.site_maps = False, {}, None, {}
        hosting.worker = SimpleNamespace(submit=self.at_once)
        hosting.notify_changed = hosting.changed.emit
        hosting.names_kept = SimpleNamespace(emit=lambda names, worlds: hosting._names_kept(names, worlds))
        for name in ("note_names", "_keep_names", "_names_kept", "_by_name", "world_named"):
            setattr(hosting, name, types.MethodType(getattr(HostingJobs, name), hosting))
        hosting.web_worlds = hosting._web_snapshot = (RECORD,)
        self.read_list()
        self.show(self.key)

    @staticmethod
    def at_once(work):
        done = Future()
        done.set_result(work())
        return done

    def read_list(self, reply=None):
        if reply is not None:
            self.site.answers["worlds/list"] = reply
        self.view.web.loading = False
        self.view.web.load()
        self.until(lambda: not self.view.web.loading and not self.model.busy)
        test_ui.settle_reads(self.app)
        self.pump()

    def assert_fresh(self, said, where):
        old = sorted({text for text in said if OLD.search(text)})
        self.assertEqual(old, [], f"old values: {where}")

    def tabs(self):
        for tab in self.page.tabs_shown():
            self.page.show_tab(tab)
            self.until(lambda: not self.model.busy)
            test_ui.settle_reads(self.app)
            self.pump()
            yield tab

    def everywhere(self):
        for tab in self.tabs():
            self.assert_fresh(texts(self.page), tab)
        self.page.show_tab("overview")
        self.window.open_view(WORLDS)
        self.window.page_enter.tween.finish()
        self.pump()
        self.assert_fresh(texts(self.view), "Worlds")
        self.window.open_view(HOME)
        self.window.page_enter.tween.finish()
        self.pump()
        self.assert_fresh(texts(self.window.views[HOME]), "Home")
        self.assert_fresh(texts(self.window), "the whole window")
        self.assert_fresh([self.window.tray_status.text(), self.window.tray.toolTip()], "tray")

    def board(self):
        return next(w for w in self.page.overview.findChildren(Overview) if not w.isHidden())

    def fact(self, name):
        """A fact of the world where a player reads it: beside its name, on its card, in the People tile and on the
        "?" of its Saves tab. None while it isn't said."""
        if name == "Map":
            return self.page.meta.text()
        if name == "Created":
            return self.page.saves_tab.head.title.mark.tip_text.partition("was made on ")[2].rstrip(".") or None
        if name == "Most players":
            limit = self.board().limit
            return str(limit) if limit else None
        line = self.view.rows_by_key()[self.key].line.findChild(CardLine)
        return next((part for part in line.words[0].split(" · ") if part in ("PvE", "PvP")), None)

    def password(self):
        """What the Settings tab says of the server password."""
        self.page.show_tab("settings")
        self.until(lambda: not self.model.busy)
        said = self.page.settings_tab.password_row.state.text()
        self.page.show_tab("overview")
        return said

    def tile(self, name):
        return self.board().tiles[name].value.text()

    def test_a_stopped_world_is_what_sharever_app_says(self):
        self.begin()
        self.assertEqual(self.page.title.text(), "Fresh Harbor")
        self.assertEqual((self.fact("Map"), self.fact("Play style"), self.fact("Most players")), ("Ragnarok", "PvE", "12"))
        self.assertEqual(self.password(), "On", "this PC starts it with the password kept here")
        self.assertEqual(self.fact("Created"), "02 Nov 2026")
        self.assertIn("3 mods", self.tile("Mods"))   # "0 of 3 mods ready" once this PC's own were looked at
        self.assertEqual(self.page.tab_buttons["mods"].text(), "Mods · 3")
        self.assertIn("Fresh Harbor", " ".join(self.words(self.key)))
        self.everywhere()

    def test_until_sharever_app_sends_it_the_day_it_was_made_is_left_out(self):
        self.begin([{key: value for key, value in SITE.items() if key != "createdAt"}, SECOND])
        self.assertIsNone(self.fact("Created"))
        self.everywhere()

    def made(self, listed, got):
        """The world's page once both answers were read: worlds/list and worlds/get with these "createdAt"s."""
        missing = object
        plain = {key: value for key, value in SITE.items() if key != "createdAt"}
        self.begin([plain if listed is missing else {**plain, "createdAt": listed}, SECOND])
        self.site.answers["worlds/get"] = dict(FULL) if got is missing else {**FULL, "createdAt": got}
        self.model.call("worlds/get", {"worldId": WORLD}, lambda *reply: None, "read this world")
        self.until(lambda: not self.model.busy)
        self.pump()
        return self.fact("Created")

    def test_created_comes_from_whichever_answer_has_it(self):
        good, other, missing = "2026-11-02T10:00:00Z", "2026-10-05T10:00:00Z", object
        for listed, got, shown in ((good, missing, "02 Nov 2026"), (missing, good, "02 Nov 2026"),
                                   (None, good, "02 Nov 2026"), ("soon", good, "02 Nov 2026"),
                                   (good, None, "02 Nov 2026"), (good, 5, "02 Nov 2026"),
                                   (good, other, "02 Nov 2026"), (missing, missing, None), (None, None, None),
                                   ("0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z", None), (5, "2026-11-02", None)):
            with self.subTest(listed=str(listed), got=str(got)):
                self.assertEqual(self.made(listed, got), shown)
                self.read_list()   # the next list without a date doesn't take it away
                self.assertEqual(self.fact("Created"), shown)
            self.doCleanups()

    def test_created_shows_for_a_world_that_never_ran_here(self):
        for made, shown in (("2026-11-02T10:00:00Z", "02 Nov 2026"), (None, None), ("soon", None)):
            with self.subTest(made):
                self.begin([SITE, {**SECOND, "createdAt": made}])
                self.show(("web", SECOND["worldId"]))
                self.assertEqual(self.fact("Created"), shown)
            self.doCleanups()

    def test_a_running_world_is_what_sharever_app_says(self):
        self.begin()
        self.read_list({"worlds": [{**SITE, "status": "running"}, SECOND]})
        self.hosting.running_with_password = lambda: False
        self.hosting.evidence = replace(test_ui.LIVE, world=WORLD_KEY, map="Zzoldmap_P", players=2, saved_at=None,
                                        join_target=JoinTarget(WORLD_KEY, "Fresh Harbor", "Ragnarok", 7777, 27015))
        self.hosting.changed.emit()
        self.pump()
        self.assertIn("Fresh Harbor", self.window.tray_status.text())
        self.everywhere()
        self.assertEqual(self.window.views[HOME].world_title.text(), "Fresh Harbor is running")
        self.window.ctx.notifier.expect_stop()
        self.notes.clear()
        self.hosting.evidence = replace(test_ui.IDLE)
        self.hosting.changed.emit()
        self.pump()
        self.assert_fresh([part for note in self.notes for part in (note.title, note.body)], "notices")
        self.assert_fresh([str(part) for toast in self.toasts for part in toast], "toasts")

    def test_its_dialogs_and_menus(self):
        self.begin()
        seen = {}

        def shown(dialog):
            seen[type(dialog).__name__] = texts(dialog)
            return Dialog.DialogCode.Rejected

        row = self.view.rows_by_key()[self.key]
        world = next(w for w in self.hosting.web_worlds if w.key == WORLD_KEY)
        with patch.object(Dialog, "exec", shown):
            self.page.world_menu.run("rename")
            self.page.world_menu.run("delete")
            self.view.ask_delete(world, None)
            self.view.edit_access(world)
            self.view.show_backups(world)
            self.view.show_details(world)
            self.view.show_handover(WORLD, world.title)
            for action in row.line.menu.actions():
                if action.isEnabled() and action.text() not in ("Change picture…", ""):
                    action.trigger()
                    self.pump()
            for button in self.page.saves.findChildren(QWidget):
                if button.isEnabled() and hasattr(button, "click") and "…" in button.text():
                    button.click()
                    self.pump()
        self.assertLessEqual({"RenameDialog", "DeleteWorldDialog", "AccessDialog", "BackupsDialog", "DetailsDialog",
                              "HandoverDialog"}, set(seen))
        for name, said in seen.items():
            # Its details say the whole truth; the password dialog holds this PC's own password, not a fact shown.
            self.assert_fresh(said, name)
            self.assertIn("Fresh Harbor", " ".join(said), name)
        menu = [part for action in row.line.menu.actions() for part in (action.text(), action.toolTip())]
        self.assert_fresh(menu, "card menu")
        self.assert_fresh([item.text for item, _name in self.page.menu_entries()], "page menu")
        self.assert_fresh([str(part) for toast in self.toasts for part in toast], "toasts")

    def test_search_finds_it_by_its_name_and_map_of_now(self):
        from sharever_connect.overlays import find_worlds
        self.begin()
        found = [hit for typed in ("Fresh", "Ragnarok") for _place, hit in find_worlds(self.window, typed)]
        self.assertEqual(len(found), 2)
        self.assert_fresh([str(part) for hit in found for part in hit], "search")
        self.assertEqual([*find_worlds(self.window, "Zzold")], [])
        with patch("sharever_connect.views.undo.hidden", return_value=True):
            self.assertEqual([*find_worlds(self.window, "Fresh")], [], "one waiting for its Undo is off this list too")

    def test_with_sharever_app_out_of_reach_the_last_known_values_stay(self):
        from sharever_connect.social import SocialError
        self.begin()
        self.read_list(SocialError("network"))
        self.assertTrue(self.view.web.error)
        self.assertEqual((self.page.title.text(), self.fact("Most players")), ("Fresh Harbor", "12"))
        self.assertIn("3 mods", self.tile("Mods"))
        self.everywhere()

    def test_started_without_sharever_app_this_pcs_record_shows_and_nothing_is_made_up(self):
        from sharever_connect.social import SocialError
        with patch.object(test_start_state.StartStateTests, "until", lambda *args, **kwargs: None):
            self.open([SITE])
        self.until(lambda: not self.model.busy)
        self.begin_offline = SocialError("network")
        self.view.web.site, self.view.web.worlds = {}, []
        self.site.answers["worlds/list"] = self.begin_offline
        hosting = self.hosting
        hosting.engine = SimpleNamespace(worlds={WORLD_KEY: RECORD}, run=None, web_deleted=lambda world_id: False,
                                         available_maps=lambda *args: (), protection=None)
        hosting.world_mods = lambda world: []
        hosting.world_access = lambda world: Access()
        hosting.web_max_players = lambda world: 63
        hosting.world_facts = lambda world: {"created": 1.0, "saved": None, "size": None, "backups": 0}
        hosting.web_worlds = (RECORD,)
        self.read_list()
        self.view.refresh()
        self.show(self.key)
        self.assertEqual((self.page.title.text(), self.fact("Map"), self.fact("Most players")),
                         ("Zzold Name", "Zzoldmap_P", "63"))
        self.assertEqual((self.tile("Mods"), self.page.tab_buttons["mods"].text()), ("Mods", "Mods"), "no number made up")
        self.assertIsNone(self.fact("Created"))
        self.page.show_tab("mods")
        self.assertIn("Not known right now", texts(self.page.panes["mods"]))
        self.assertFalse([text for text in texts(self.page) if "without mods" in text or text in ("No mods", "None")])

    # A change while the page is open ---------------------------------------------------------------
    def update(self, change, mods=None):
        """The next worlds/update goes through on sharever.app, and its list says so from then on."""
        self.site.answers["worlds/update"] = {"revision": 10}
        self.site.answers["worlds/get"] = {**FULL, "revision": 10, **change, **({"mods": mods} if mods else {})}
        self.site.answers["worlds/list"] = {"worlds": [{**SITE, "revision": 10, **change}, SECOND]}

    def test_a_rename_shows_at_once_with_the_page_where_it_was(self):
        self.begin()
        self.window.resize(1100, 620)
        self.page.show_tab("overview")
        self.pump()
        area = self.page
        while not isinstance(area, QScrollArea):
            area = area.parentWidget()
        bar = area.verticalScrollBar()
        self.assertGreater(bar.maximum(), 60, "nothing to scroll: the test proves nothing")
        bar.setValue(50)
        self.pump()
        tabs = {key: getattr(self.page, f"{key}_tab", None) for key in ("settings", "mods")}
        self.view.web.loaded_at = time.monotonic()   # just read: the next read by itself is seconds away
        self.update({"name": "Newest Name"})

        def accept(dialog):
            dialog.field.setText("Newest Name")
            return Dialog.DialogCode.Accepted

        from sharever_connect.views.world_menu import RenameDialog
        with patch.object(RenameDialog, "exec", accept):
            self.page.world_menu.run("rename")
        self.until(lambda: self.page.title.text() == "Newest Name" and not self.model.busy)
        self.assertEqual(self.key, self.page.key)
        self.pump()
        self.assertEqual((self.page.tab, bar.value()), ("overview", 50))
        self.assertEqual(tabs, {key: getattr(self.page, f"{key}_tab", None) for key in tabs}, "no tab was built again")
        self.assertEqual(self.hosting.engine.worlds[WORLD_KEY].title, "Newest Name")
        self.assertEqual([call[2]["name"] for call in self.site.calls if call[1:2] == ("worlds/update",)], ["Newest Name"])
        said = texts(self.window)
        self.assertFalse([text for text in said if "Fresh Harbor" in text])
        self.assertIn("It’s called Newest Name now.", str(self.toasts))

    def test_a_save_of_mods_or_settings_shows_at_once_and_keeps_the_open_tab(self):
        self.begin()
        for tab, body, change, check in (
                ("mods", {"mods": FULL["mods"] + [{"id": "111222333", "label": "x", "enabled": True}]},
                 {"modsCount": 4}, lambda: self.page.tab_buttons["mods"].text() == "Mods · 4" and "4 mods" in self.tile("Mods")),
                ("settings", {"settings": {"MaxPlayers": 20, "serverPVE": False}}, {"maxPlayers": 20, "pve": False},
                 lambda: self.fact("Most players") == "20" and self.fact("Play style") == "PvP")):
            with self.subTest(tab):
                self.page.show_tab(tab)
                self.until(lambda: not self.model.busy)
                kept = getattr(self.page, f"{tab}_tab")
                self.view.web.loaded_at = time.monotonic()
                self.update(change, body.get("mods"))
                answered = []
                # As every page sends it: the world's own tabs, the Mods page, a followed list.
                with patch.object(self.view.web, "load") as read_again:
                    self.model.call("worlds/update", {"worldId": WORLD, "expectedRevision": 9, **body},
                                    lambda *reply: answered.append(reply), "save")
                    self.until(lambda: bool(answered))
                    self.pump()
                    self.assertTrue(check(), ("not shown before the list is read again",
                                              self.page.tab_buttons["mods"].text(), self.tile("Mods"),
                                              self.fact("Most players"), self.fact("Play style")))
                read_again.assert_called()
                self.view.web.load()
                self.assertIs(getattr(self.page, f"{tab}_tab"), kept)
                self.assertEqual(self.page.tab, tab)
                self.until(lambda: not self.model.busy)

    def test_an_older_list_on_its_way_never_brings_the_old_name_back(self):
        self.begin()
        web, late = self.view.web, []
        real = web.social.call
        with patch.object(web.social, "call", lambda path, body, then, action="", **more: late.append(then) or True):
            web.load()
            web.learn(WORLD, {"name": "Newest Name"})
            late[0]({"worlds": [dict(SITE), dict(SECOND)]}, None, None)
            self.pump()
            self.assertEqual(self.page.title.text(), "Newest Name")
            web.load()
            late[1]({"worlds": [{**SITE, "name": "Newer Still"}, dict(SECOND)]}, None, None)
            self.pump()
        self.assertEqual(self.page.title.text(), "Newer Still", "a list asked for after it is the truth again")
        self.assertIsNotNone(real)

    def test_the_same_list_again_builds_nothing_again(self):
        self.begin()
        self.read_list()
        row, title = self.view.rows_by_key()[self.key], self.page.overview_layout.itemAt(0).widget()
        for _ in range(3):
            self.read_list({"worlds": [{**SITE, "updatedAt": f"2026-12-24T01:00:0{_}Z"}, dict(SECOND)]})
        self.assertIs(self.view.rows_by_key()[self.key], row)
        self.assertIs(self.page.overview_layout.itemAt(0).widget(), title)

    def test_deleting_asks_for_the_name_sharever_app_has_now(self):
        self.begin()
        web_only = {**SITE, "worldId": SECOND["worldId"], "name": "Page’s old name", "status": "stopped"}
        self.view.web.site[SECOND["worldId"]] = {**web_only, "name": "Its new name"}
        asked = []
        self.site.answers["worlds/delete"] = {"ok": True}
        with patch.object(Dialog, "exec", lambda dialog: asked.append(dialog.expected) or
                          dialog.field.setText("Its new name") or Dialog.DialogCode.Accepted):
            self.page.world_menu.ask_delete(("web", web_only), [(SECOND["worldId"], "Page’s old name")],
                                            {})
        self.until(lambda: not self.model.busy)
        self.assertEqual(asked, ["Its new name"])
        self.assertIn(("parity", "worlds/delete", {"worldId": SECOND["worldId"], "confirmName": "Its new name"}),
                      self.site.calls)

    def test_homes_last_world_follows_a_rename(self):
        self.open((SITE, SECOND))
        self.window.ctx.ui.set(last_world="Zzold Name")
        self.hosting.web_worlds = (RECORD,)
        self.view.web.tell_names()
        self.assertEqual(self.window.ctx.ui.last_world, "Fresh Harbor")
