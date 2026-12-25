"""Every page at the window sizes small laptops get (23 Dec: a friend's Mod Builder had a side column of 300 px, text
cut to one letter and headings cut): 1366x768 and 1920x1080 at 100, 125, 150 and 175 %, each with the window as
Connect opens it there (layout_fit.small_windows). Logical sizes, so one process and one window do them all.

Each page is filled as somebody who plays a lot has it: long names, forty mods, many worlds, a running world. Each
state is set up once, then the window takes every size; layout_fit.every_problem looks for words cut, columns
squeezed, parts on top of each other or outside their card, and anything that scrolls sideways or can't be
reached. The Mods page and the dialogs are in tests/test_small_windows_mods.py.

SMALL_SHOTS=<folder> keeps a picture of each page with a problem; SMALL_SHOTS_ALL=1 of every page."""

import os
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QEvent

from sharever_connect.frame_clock import clock
from sharever_connect.views import common as V
from tests import test_ui
from tests.layout_fit import every_problem, small_windows

WORLD = "6f1c3f8e-0000-4000-8000-000000000001"
LONG_WORLD = "The Long Island Of Tom & Jerry Who Play Together On A Friday"   # 60 at most; "&" as people write it
LONG_PERSON = "Bartholomew Featherstonehaugh & Norwich"
LONG_MOD = "Super Structures & Automated Everything, the Complete Edition with Every Add-on"
FORTY = [{"id": str(731604991 + n * 1013), "label": (LONG_MOD if n % 5 == 0 else f"Primal Fear part {n}"),
          "enabled": n % 7 != 3} for n in range(40)]


class Walk:
    """Sizes a window, waits for its layouts and collects what is wrong with a page at each size."""

    def __init__(self, app, window, sizes=None):
        self.app, self.window, self.found = app, window, []
        self.sizes = sizes or self.widths()
        self.shots = os.environ.get("SMALL_SHOTS")

    @staticmethod
    def widths():
        """One window of each width: a page scrolls down, so 966x527 and 971x530, or 1360x695 and 1360x900, show
        the same thing (a dialog, which has to fit the height too, is checked at each)."""
        found = []
        for size, _area in small_windows():
            if not found or size[0] - found[-1][0] > 10:
                found.append(size)
        return found

    def settle(self, seconds=0.0):
        end = time.perf_counter() + seconds
        self.app.processEvents()
        late = time.perf_counter() + 5
        while time.perf_counter() < end or clock().running and time.perf_counter() < late:
            self.app.processEvents()   # what still moves (a group unfolding) is measured where it ends
        for _ in range(6):
            self.app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def check(self, name, root, sizes=None):
        for width, height in sizes or self.sizes:
            self.window.resize(width, height)
            self.settle()
            self.look(f"{name} at {width}x{height}", root)

    def look(self, where, root):
        found = every_problem(root)
        for turn in range(20):   # a page still on its way (a group unfolding, a reply just shown) gets the time it takes
            if not found:
                break
            self.settle(0.05)
            again = every_problem(root)
            if again == found and not clock().waiting and turn >= 3:
                break
            found = again
        self.note(where, root, found)

    def note(self, where, root, found):
        self.found.extend(f"{where}: {problem}" for problem in found)
        if self.shots and (found or os.environ.get("SMALL_SHOTS_ALL")):
            Path(self.shots).mkdir(parents=True, exist_ok=True)
            root.grab().save(str(Path(self.shots) / ("".join(c if c.isalnum() else "_" for c in where) + ".png")))


def web_rows():
    from tests.test_layout_048 import ROWS
    first = {**ROWS[0], "worldId": WORLD, "name": LONG_WORLD, "role": "owner", "crewName": "The Friday Night Crew",
             "hostName": LONG_PERSON, "modsCount": 40}
    more = [{**ROWS[1], "worldId": f"22222222-0000-4000-8000-0000000000{n:02d}", "name": f"Ragnarok Weekend {n}",
             "hostName": LONG_PERSON} for n in range(12)]
    return [first, *ROWS, *more]


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class SmallWindowTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def open_page(self, window, key):
        window.open_view(key)
        window.page_enter.end()
        self.walk.settle(0.02)
        return window.views[key]

    def start(self, evidence):
        from sharever_connect.social import Crew, Friends, Person
        from sharever_connect.social_qt import SocialModel
        from tests.test_friends import ALEX, CREW, ME, FakeSocialClient, people, session
        client = FakeSocialClient()
        client.state = Friends(tuple(people()) + tuple(Person(f"u-{n}", LONG_PERSON, "bartholomew_the_long")
                                                      for n in range(2)), client.state.incoming, client.state.outgoing)
        client.crew_list = (Crew(CREW, "The Friday Night Crew Of Everybody Who Plays Together", "owner",
                                 (Person(ME, "Me", "me", "owner"), Person(ALEX, LONG_PERSON, "alex", "member")),
                                 ((WORLD, LONG_WORLD),)),)
        client.answers["worlds/list"] = {"worlds": web_rows()}
        social = SocialModel(client, session())
        self.addCleanup(social.close)
        self.social = social
        window = self.make(evidence, social=social)
        # Less motion: pages and groups are there at once, so the walk only waits for layouts
        self.enterContext(mock.patch("sharever_connect.platform.system_reduces_motion", return_value=True))
        window.friends_feed.stop()
        window.guide.close_guide()
        window.tour.hide()
        window.can_save = False
        window.show()
        self.walk = Walk(self.app, window)
        return window

    def done(self):
        found = self.walk.found
        self.assertEqual(found, [], f"{len(found)}\n" + "\n".join(found))

    def test_the_pages(self):
        window = self.start(test_ui.IDLE)
        for name, key in (("Home", V.HOME), ("Support", V.SUPPORT), ("Help", V.HELP), ("Diagnostics", V.DIAGNOSTICS)):
            view = self.open_page(window, key)
            self.walk.check(name, view)
        window.ui.set(tour_done=True)
        home = self.open_page(window, V.HOME)
        home.refresh_tour()
        self.walk.check("Home, tour done", home)
        self.open_page(window, V.DIAGNOSTICS)
        view.activity.header.clicked.emit()   # All checks is open from the start
        self.walk.settle(0.3)
        self.walk.check("Diagnostics opened", view)
        view = window.views[V.SETTINGS]
        self.open_page(window, V.SETTINGS)
        self.walk.check("Settings", view)
        for key in view.section_pages:
            view.open_section(key)
            self.walk.settle(0.3)
            self.walk.check(f"Settings › {key}", view)
        view = self.open_page(window, V.FRIENDS)
        for _ in range(4):
            window.friends_feed.tick()
            self.walk.settle(0.05)
        for tab in list(view.panels):
            view.show_tab(tab)
            self.walk.settle(0.05)
            self.walk.check(f"Friends › {tab}", view)
        self.done()

    def test_new_world(self):
        window = self.start(test_ui.IDLE)
        view = window.views[V.NEW_WORLD]
        view.start()
        view.name_field.setText(LONG_WORLD)
        self.open_page(window, V.NEW_WORLD)
        self.walk.check("New world", view)
        self.walk.check("New world's bar", window.create_strip)
        view.maps.set_open(True, animate=False)
        self.walk.settle(0.1)
        self.walk.check("New world with every map", view)
        view.maps.set_open(False, animate=False)
        view.show_part("play")
        self.walk.settle(0.3)
        self.walk.check("New world, lower down", view)
        view.adjust.set_expanded(True, animate=False)
        self.walk.settle(0.1)
        self.walk.check("New world with every setting", view)
        for category in ("Taming", "Stats"):
            view.editor.open_category(category)
            self.walk.settle(0.1)
            self.walk.check(f"New world settings › {category}", view)
        view.editor.search.setText("multiplier")
        view.editor.show_search()
        self.walk.settle(0.1)
        self.walk.check("New world settings searched", view)
        view.adjust.set_expanded(False, animate=False)
        view.mods_card.set_expanded(True, animate=False)
        view.mod_picker.lookup = lambda ids: {}
        view.mod_picker.set_mods(tuple((m["id"], m["label"], m["enabled"]) for m in FORTY))
        self.walk.settle(0.2)
        self.walk.check("New world with forty mods", view)
        view.mods_card.set_expanded(False, animate=False)
        view.show_part("who")
        self.walk.settle(0.3)
        self.walk.check("New world, who can play", view)
        self.done()

    def worlds(self, window):
        view = self.open_page(window, V.WORLDS)
        view.completed((), "", True)
        view.web.load()
        end = time.monotonic() + 5
        while (self.social.busy or self.social.loading) and time.monotonic() < end:
            self.walk.settle(0.01)
        self.walk.settle(0.1)
        return view

    def test_worlds_and_a_worlds_page(self):
        from sharever_connect.world_access import Access
        from tests.test_ui import WORLD_LIST
        window = self.start(test_ui.IDLE)
        self.hosting.world_access = lambda _world: Access(max_players=10)
        self.hosting.snapshots.return_value = test_ui.ScreenTests.backups(self) * 4
        view = self.worlds(window)
        late = time.monotonic() + 10   # a busy PC builds the rows a moment later
        while len(view.rows_by_key()) <= 15 and time.monotonic() < late:
            self.walk.settle(0.02)
        self.assertGreater(len(view.rows_by_key()), 15)
        self.walk.check("Worlds", view)
        key = next(k for k in view.rows_by_key() if k[0] == "web" and WORLD in str(k[1]))
        view.select(key)
        window.page_enter.end()
        page = window.views[V.HOSTING]
        from tests.test_every_fold import EDITABLE
        editable = {**EDITABLE, "name": LONG_WORLD, "mods": FORTY}

        def call(path, body, then, action="", **_more):
            then(dict(editable) if path == "worlds/get" else
                 {"admins": []} if path == "worlds/in-game-admins" else {"ok": True}, None, None)
            return True
        from sharever_connect.social import Members, Person
        self.enterContext(mock.patch.object(page.world_menu, "call", call))
        members = Members("friends", "", "", (Person("u-1", "Me", "me", "owner", True), Person("u-2", LONG_PERSON, "bart",
                                                                                          "admin"),
                                              Person("u-3", LONG_PERSON[::-1].title(), "", "player")))
        self.enterContext(mock.patch.object(self.social, "members", lambda _id, then: then(members, None) or True))
        for tab in ("overview", "settings", "mods", "people", "saves"):
            page.show_tab(tab)
            page.fill()
            test_ui.settle_reads(self.app)
            self.walk.settle(0.2)
            self.walk.check(f"World › {tab}", page)
        page.show_tab("settings")
        tab = page.settings_tab
        self.walk.check("World › settings, Simple", page)
        tab.show_view("all")
        for name in list(tab.folds):
            fold = tab.folds[name][0]
            fold.set_expanded(True, animate=False)
            self.walk.settle(0.05)
            self.assertGreater(fold.body.height(), 100, f"{name} is open")
            self.walk.check(f"World › settings › {name}", page)
            fold.set_expanded(False, animate=False)
        tab.search.setText("multiplier")
        tab.show_search()
        self.walk.settle(0.1)
        self.walk.check("World › settings searched", page)
        view.select(("local", WORLD_LIST[0].key))
        window.page_enter.end()
        for tab in ("overview", "settings", "mods", "people", "saves"):
            page.show_tab(tab)
            test_ui.settle_reads(self.app)
            self.walk.settle(0.1)
            self.walk.check(f"A world on this PC › {tab}", page)
        self.done()

    def test_a_running_world(self):
        live = replace(test_ui.LIVE, join_target=replace(test_ui.LIVE.join_target, session=LONG_WORLD))
        window = self.start(live)
        self.walk.check("Home while hosting", self.open_page(window, V.HOME))
        view = self.worlds(window)
        self.walk.check("Worlds while hosting", view)
        view.select(("local", "island"))
        window.page_enter.end()
        page = window.views[V.HOSTING]
        page.show_tab("live")
        self.walk.settle(0.2)
        self.walk.check("World › live", page)
        page.hosting_view.technical.set_expanded(True)
        self.walk.settle(0.2)
        self.walk.check("World › live, technical details", page)
        self.done()


if __name__ == "__main__":
    unittest.main()
