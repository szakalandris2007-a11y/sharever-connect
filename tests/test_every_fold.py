"""Every foldable in Connect, by name, at the default window and at a maximized 1440p one (20 Dec, the owner:
"mINDENHOL VAN ILYEN UGRAÁLKÁS, MINDENHOL JAVITSD, ELLENÖRZID"). Each is opened, closed back and turned round
mid-way one display frame at a time on a held clock; every frame on screen must be what the window draws fresh,
and the cards below move as one piece with no snap. Folds that show only with data get fake data; folds that
show only in one state are shown for the test. A fold that can't be found fails the test: a renamed or moved
fold can't drop out of it unseen.

FOLD_REPORT=<file> writes one line per fold and size (frames, stale frames, the worst) for the before and after
table."""

import json
import os
import unittest
from unittest import mock

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect.components import Collapsible, FoldCard, reveal
from sharever_connect.views import common as V
from tests import test_ui
# The module, not the class: a TestCase named at this module's top level is collected here too, and every
# fold-frame test ran twice in the full suite (100 s of the release gate's 30 minutes).
from tests import test_fold_frames as fold_frames
from tests.test_fold_frames import wait

WORLD = "6f1c3f8e-0000-4000-8000-000000000001"
EDITABLE = {"worldId": WORLD, "name": "Crew Island", "mapId": "TheIsland", "revision": 3, "role": "owner",
            "canEdit": True, "settings": {"MaxPlayers": 10, "serverPVE": True, "DifficultyOffset": 0.5,
                                          "XPMultiplier": 2.0}}


class FakeSite:
    def __init__(self):
        self.calls = []

    def call(self, path, body, then, action):
        self.calls.append(path)
        then(dict(EDITABLE) if path == "worlds/get" else {"ok": True}, None, None)
        return True


def toggle_of(fold):
    if isinstance(fold, Collapsible):
        return fold.header.click
    return fold.header.clicked.emit


def below_of(fold):
    parent = fold.parentWidget()
    layout = parent.layout() if parent is not None else None
    if layout is None or layout.indexOf(fold) < 0:
        return None
    for index in range(layout.indexOf(fold) + 1, layout.count()):
        widget = layout.itemAt(index).widget()
        if widget is not None and widget.isVisible():
            return widget
    return None


def scroll_to(fold):
    """Bring ``fold`` into its page's view, as it is when someone clicks it (a fold out of sight snaps)."""
    from PySide6.QtWidgets import QScrollArea
    parent = fold.parentWidget()
    while parent is not None and not isinstance(parent, QScrollArea):
        parent = parent.parentWidget()
    if parent is not None:
        parent.ensureWidgetVisible(fold, 0, 120)
        wait(200)


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class EveryFoldTests(fold_frames.FoldFrameTests):
    locals().update({n: None for n in dir(fold_frames.FoldFrameTests) if n.startswith("test_")})

    def open_page(self, window, key):
        window.open_view(key)
        window.page_enter.tween.finish()
        wait(350)
        return window.views[key]

    # Each returns [(name, toggle, below, kind)]; kind "fold" runs open, back and rapid, "away" folds once.
    def diagnostics(self, window):
        view = self.open_page(window, V.DIAGNOSTICS)
        return [("Diagnostics · All checks", view.all_checks), ("Diagnostics · Activity log", view.activity)]

    def help(self, window):
        view = self.open_page(window, V.HELP)
        groups = [c for c in view.findChildren(FoldCard) if c.isVisible()]
        return [(f"Help · {g.title.text()}", g) for g in groups[:2]]

    def support(self, window):
        view = self.open_page(window, V.SUPPORT)
        return [(f"Support · {f.title.text()}", f) for f in (view.costs, view.supporters)]

    def settings(self, window):
        view = self.open_page(window, V.SETTINGS)
        key = "more"   # the first page's cards are always open
        view.open_section(key)
        wait(400)
        groups = [g for g in view.section_pages[key].findChildren(FoldCard)
                  if g.header.isVisible()][:2]
        return [(f"Settings › {key} · {g.title.text()}", g) for g in groups]

    def new_world(self, window):
        view = window.views[V.NEW_WORLD]
        view.start()
        self.open_page(window, V.NEW_WORLD)
        return [("New world · Adjust", view.adjust), ("New world · Mods", view.mods_card)]

    def worlds(self, window):
        from sharever_connect.ark_worlds import World
        gone = World("e" * 32, "TheIsland", "Old Island", "x")
        self.hosting.deleted_worlds = mock.MagicMock(return_value=[(gone, "2026-12-07T10:00:00Z", 4)])
        view = self.open_page(window, V.WORLDS)
        view.completed((), "", True)
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        wait(300)
        return [("Worlds · Recently deleted", view.deleted_card)]

    def world_page(self, window):
        worlds = self.open_page(window, V.WORLDS)
        local = next(k for k in worlds.rows_by_key() if k[0] == "local")
        worlds.select(local)
        wait(500)
        page = window.views[V.HOSTING]
        page.show_tab("overview")
        wait(250)
        folds = [(f"World · {f.title.text()}", f) for f in page.overview.findChildren(FoldCard) if f.isVisible()]
        mods = worlds.mods_fold(None, "Crew Island", local_mods=[("731604991", "Structures Plus"), ("1404697612", "Awesome Spyglass")])
        page.overview_layout.addWidget(mods)
        wait(250)
        folds.append(("World · Mods", mods))
        return folds

    def world_settings(self, window):
        worlds = self.open_page(window, V.WORLDS)
        worlds.select(next(iter(worlds.rows_by_key())))
        wait(400)
        page = window.views[V.HOSTING]
        site = FakeSite()
        web = ("web", {"worldId": WORLD, "name": "Crew Island", "mapId": "TheIsland", "role": "owner"})
        self.enterContext(mock.patch.object(page, "source", lambda: web))   # this window's page only
        self.enterContext(mock.patch.object(page.world_menu, "call", site.call))
        page.show_tab("settings")
        wait(400)
        page.settings_tab.show_view("all")
        wait(400)
        name, (fold, *_) = next(iter(page.settings_tab.folds.items()))
        return [(f"World · Settings · {name}", fold)]

    def technical(self, window):
        page = self.open_page(window, V.HOSTING)   # the Live tab: the world running here
        hosting = page.hosting_view
        # Shown while a world runs, is joined or has copies on their way: one copy listed keeps it shown here.
        self.enterContext(mock.patch.object(hosting.copy_list, "refresh", lambda *a: ["a copy"]))
        hosting.refresh()
        reveal(hosting.technical, True, animate=False)
        wait(250)
        return [("World › Live · Technical details", hosting.technical)]

    def visit_technical(self, window):
        folds = []
        visit = self.open_page(window, V.HOSTING).visit
        visit.show()
        visit.technical.show()   # Live's card while playing on a friend's world
        wait(250)
        folds.append(("World › Visiting · Technical details", visit.technical))
        return folds

    def setup_card(self, window):
        home = self.open_page(window, V.HOME)
        card = home.setup
        reveal(card, True, animate=False)   # Get ready to play, while steps are left
        wait(250)
        return [("Home · Get ready to play (dismiss)", card.dismiss, below_of(card), "away")]

    def crews(self, window):
        from sharever_connect.views.common import FRIENDS
        view = self.open_page(window, FRIENDS)
        feed = window.friends_feed
        for _ in range(4):
            feed.tick()
            wait(60)
        view.show_tab("crews")
        wait(350)
        cards = [w for w in view.crews_panel.findChildren(QWidget) if hasattr(w, "crew_members") and w.isVisible()]
        return [("Friends · a crew", cards[0].crew_chevron.click, below_of(cards[0]), "fold")] if cards else []

    PLACES = ("diagnostics", "help", "support", "settings", "new_world", "worlds", "world_page", "world_settings",
              "technical", "visit_technical", "setup_card", "crews")
    # One window for the places named together, in the order of PLACES. Each of the first six is a page of its
    # own and leaves the others as it found them, and the sidebar folds the same on any page's window: a window
    # for each of them cost 14 of this test's 150 seconds (23 Dec). The places that change what a page shows (a
    # world chosen, its settings read from a fake site, cards shown for the test) keep a window of their own.
    WINDOWS = (("diagnostics", "help", "support", "settings", "new_world", "worlds"), ("world_page",),
               ("world_settings",), ("technical",), ("visit_technical",), ("setup_card",), ("crews", "sidebar"))
    EXPECTED = ("Diagnostics · All checks", "Diagnostics · Activity log", "Help · ", "Support · Where the money goes",
                "Support · Supporters", "Settings › ",
                "New world · Adjust", "New world · Mods", "Worlds · Recently deleted",
                "World · Mods", "World · Settings · ",
                "World › Live · Technical details", "World › Visiting · Technical details",
                "Home · Get ready to play (dismiss)", "Friends · a crew", "Sidebar")

    def make_window(self, size):
        from tests.test_friends import FakeSocialClient, session
        from tests.test_world_page_ahead import WORLDS_6
        from sharever_connect.social_qt import SocialModel
        social = SocialModel(FakeSocialClient(), session())
        self.addCleanup(social.close)
        window = self.make(test_ui.IDLE, worlds=WORLDS_6, social=social)
        window.friends_feed.stop()
        window.guide.close_guide()
        window.tour.hide()
        window.can_save = False
        window.resize(*size)
        window.show()
        wait(300)
        return window

    def verdict(self, stale, ys, rapid):
        if not stale:
            return "it didn't move"
        if max(stale) != 0:
            return f"stale frames: {sum(1 for s in stale if s)} (worst {max(stale)})"
        steps = [b - a for a, b in zip(ys, ys[1:])]
        if len(steps) >= 2:
            travel = max(abs(y - ys[0]) for y in ys) or 1
            if sum(1 for a, b in zip(steps, steps[1:]) if a * b < 0) > (1 if rapid else 0):
                return f"back and forth {steps}"
            if max(abs(s) for s in steps) > max(travel / 2, 40):
                return f"a snap {steps}"
        return None

    def test_every_fold_by_name(self):
        report = os.environ.get("FOLD_REPORT")
        lines, failures, found = [], [], set()
        self.assertEqual([place for places in self.WINDOWS for place in places], [*self.PLACES, "sidebar"])
        for size in ((1360, 900), (2560, 1440)):
            for places in self.WINDOWS:
                window = self.make_window(size)
                for place in places:
                    if place == "sidebar":
                        self.open_page(window, V.HOME)
                        for run in ("fold", "unfold", "rapid"):
                            stale, _ = self.step(window, window.toggle_sidebar, rapid=run == "rapid")
                            lines.append({"fold": "Sidebar", "size": f"{size[0]}x{size[1]}", "run": run,
                                          "frames": len(stale), "stale": sum(1 for s in stale if s),
                                          "worst": max(stale, default=0), "ok": bool(stale) and max(stale) == 0})
                            if not stale or max(stale):
                                failures.append(f"{size} Sidebar {run}: stale {stale}")
                        found.add("Sidebar")
                        continue
                    for entry in getattr(self, place)(window):
                        name, fold = entry[0], entry[1]
                        if len(entry) == 4:
                            toggle, below, kind = fold, entry[2], entry[3]
                        else:
                            toggle, below, kind = toggle_of(fold), below_of(fold), "fold"
                            scroll_to(fold)
                        found.add(name)
                        runs = ("first",) if kind == "away" else ("first", "back", "rapid")
                        for run in runs:
                            pictured = []

                            def turn(toggle=toggle, fold=fold):
                                toggle()
                                pictured.append(getattr(fold, "_shot", None) is not None)

                            stale, ys = self.step(window, turn, below, rapid=run == "rapid")
                            problem = self.verdict(stale, [] if pictured and pictured[0] else ys, run == "rapid")
                            lines.append({"fold": name, "size": f"{size[0]}x{size[1]}", "run": run,
                                          "frames": len(stale), "stale": sum(1 for s in stale if s),
                                          "worst": max(stale, default=0), "ok": problem is None})
                            if problem:
                                failures.append(f"{size} {name} {run}: {problem}")
                        if len(entry) == 3 and callable(entry[2]):
                            entry[2]()   # leave a sub-page
                            wait(250)
                window.close()
                self.retire(window)   # deleted now: the next window doesn't run alongside it
        if report:
            with open(report, "w", encoding="utf-8") as out:
                json.dump(lines, out, indent=1)
        missing = [want for want in self.EXPECTED if not any(name.startswith(want) for name in found)]
        self.assertEqual(missing, [], "folds not found")
        self.assertEqual(failures, [], "\n".join(failures))

    def test_a_fold_is_stepped_every_frame_whatever_frames_cost_before(self):
        """The steps are one display frame each, whatever this process saw frames cost earlier. The clock keeps what
        big frames cost per window size (the last runs, the dearest counts) and paces big motion by it; in the
        release gate one slow page fade of an earlier test at 1360 x 900 (30 ms) made the fold here step every
        third refresh, and World · Settings · Breeding turned round in one jump: "a snap [59, -59]" (22 Dec)."""
        from sharever_connect import frame_clock
        window = self.make_window((1360, 900))
        name, fold = self.world_settings(window)[0]
        # Live, the way it folds at 150 %: its steps show on the page.
        self.enterContext(mock.patch("sharever_connect.components.FOLD_SNAPSHOT", False))
        scroll_to(fold)
        clock = frame_clock.clock()
        # What an earlier test left: page fades at this size that cost 40 ms a frame.
        self.enterContext(mock.patch.dict(clock.seen, {(clock.size_key, "page"): [40.0]}))
        for run in ("first", "back", "rapid"):
            stale, ys = self.step(window, toggle_of(fold), below_of(fold), rapid=run == "rapid")
            self.assertIsNone(self.verdict(stale, ys, run == "rapid"), f"{name} {run}: {ys}")
            self.assertGreater(len(ys), 12 if run == "rapid" else 40, f"{name} {run}: a step every frame")
        window.close()
        self.retire(window)


if __name__ == "__main__":
    unittest.main()
