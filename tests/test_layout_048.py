"""0.4.8 layout: every screen, row state and dialog fits at 820, 1080, 1280, 1920 and 2560 px.

Checks, on each screen at each width:
* nothing (button or label) reaches past the window's right edge;
* a label that doesn't wrap shows its whole text;
* every "?" sits right after the words it explains;
* no row says the same thing twice;
* a dialog is never taller than 90% of the screen, and never wider than it needs.

``scenes()`` here builds the screens; the screenshot script for the release report uses it too.
"""

import time
import unittest
from unittest.mock import MagicMock

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel

from sharever_connect.views.common import DIAGNOSTICS, HELP, HOME, HOSTING, SETTINGS, WORLDS
from tests import test_social, test_web_start

QtCase = test_social.QtCase
FRESH, ClaimingClient = test_web_start.FRESH, test_web_start.ClaimingClient

SIZES = [(820, 560), (1080, 760), (1280, 800), (1920, 1080), (2560, 1440), (3840, 2160)]   # the plan's matrix
CREW = {"role": "member", "crewName": "Crew", "hostDeviceId": "pc-2", "hostName": "Anna", "revision": 3,
        "hostIsThisDevice": False, "modsCount": 0}


def world_id(n):
    return f"11111111-0000-4000-8000-00000000000{n}"


ROWS = [
    {**FRESH, **CREW, "worldId": world_id(1), "name": "Crew Island", "status": "stopped"},
    {**FRESH, **CREW, "worldId": world_id(2), "name": "Ragnarok Weekend", "mapId": "Ragnarok", "status": "stopped",
     "effectiveStatus": "starting", "step": "world.prepare", "startingOn": {"deviceId": "pc-3", "name": "Christopher"}},
    {**FRESH, **CREW, "worldId": world_id(3), "name": "Scorched Friends", "mapId": "ScorchedEarth_P",
     "status": "running", "hostName": "Alexandria"},
    {**FRESH, **CREW, "worldId": world_id(4), "name": "Valguero Long Name Server For The Whole Crew",
     "mapId": "Valguero_P", "status": "stopping"},
    {**FRESH, **CREW, "worldId": world_id(5), "name": "Lost Island", "mapId": "LostIsland", "status": "stopped",
     "lastStartFailure": {"name": "Laptop", "step": "prepare", "at": "2026-12-09T20:00:00Z"}},
    {**FRESH, **CREW, "worldId": world_id(6), "name": "Fjordur Mods", "mapId": "Fjordur", "status": "stopped",
     "modsCount": 3},
    {**FRESH, "worldId": world_id(7), "name": "Brand New World", "status": "not_started"},
    {**FRESH, **CREW, "worldId": world_id(8), "name": "The Center", "mapId": "TheCenter", "status": "stopped"},
]
CREW_LINES = {
    world_id(1): "Latest save on this PC ✓ · 3 min ago",
    world_id(2): "Newer save on Christopher’s PC (1 min ago): getting it… 45%",
    world_id(3): "Saved on Alexandria’s PC · copy kept here ✓",
    world_id(4): "Stopping · saving the final copy…",
    world_id(5): "Waiting for Gaming PC to finish saving…",
    world_id(6): "Newer save on Anna’s PC (12 min ago): not here yet",
    world_id(8): "Your copy is from 2 h ago",
}


class Scenes(test_social.QtCase):
    make = test_social.ScreenTests.make
    drain = test_social.ScreenTests.drain
    parity_window = test_social.ScreenTests.parity_window

    def pump(self, times=6):
        for _ in range(times):
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            self.app.processEvents()

    def problems(self, root, window, name):
        """What doesn't fit on ``root`` (a page or a dialog) in ``window``."""
        found = []
        right = window.width()
        for widget in root.findChildren(QAbstractButton) + root.findChildren(QLabel):
            if not widget.isVisible() or widget.window() is not window or widget.width() <= 1:
                continue
            text = widget.text() if not isinstance(widget, QLabel) else QLabel.text(widget)
            edge = widget.mapTo(window, QPoint(widget.width(), 0)).x()
            if edge > right + 1:
                found.append(f"{name}: “{text[:40]}” is cut off ({edge} > {right})")
            if (isinstance(widget, QLabel) and not widget.wordWrap() and text and widget.pixmap().isNull()
                    and "<" not in text and widget.textFormat() != 1 and not widget.property("elides")):
                need = widget.fontMetrics().horizontalAdvance(text.split("\n")[0])
                if need > widget.contentsRect().width() + 2:
                    found.append(f"{name}: “{text[:40]}” is clipped ({need} > {widget.contentsRect().width()})")
        found += self.hint_problems(root, name)
        return found

    def hint_problems(self, root, name):
        from sharever_connect.components import Hint, HintedText
        found = []
        for mark in root.findChildren(Hint):
            if not mark.isVisible():
                continue
            words = mark.parentWidget()
            if not isinstance(words, HintedText):
                continue   # a "?" of its own (a section's), not glued to words
            gap = mark.x() - words.end_of_words()
            if not 0 <= gap <= 12:
                found.append(f"{name}: “?” of “{words.text()[:30]}” is {gap}px from its words")
        return found

    def worlds_window(self, rows=ROWS):
        window = self.parity_window()
        window.ui.guide_closed = True
        crew = MagicMock(available=True, can_pull=True, starting=None, pulling=None, waiting={}, known={})
        crew.copy_for.return_value = {"sha256": "a" * 64}
        crew.status.side_effect = lambda wid, *a, **k: CREW_LINES.get(wid, "")
        crew.install.return_value = None
        window.ctx.crew = crew
        self.fake.__class__ = ClaimingClient
        self.fake.claim_error = None
        self.fake.answers = {"worlds/list": {"worlds": rows}}
        view = self.screens.worlds_with(window)
        view.ready_host.row_text = lambda world: ("Ready to host ✓ · save from 22:14"
                                                  if world.get("worldId") == world_id(1) else "")
        view.web.load()
        self.settle(self.model)
        self.drain()
        return window, view

    def at(self, window, width, height, page=None):
        window.resize(width, height)
        if page is not None:
            window.open_view(page)
        self.pump()


class PageLayoutTests(Scenes):
    def test_every_page_fits_at_every_width(self):
        window = self.parity_window()
        window.ui.guide_closed = True
        found = []
        for width, height in SIZES:
            for name, page in (("Home", HOME), ("Hosting", HOSTING), ("Settings", SETTINGS),
                               ("Diagnostics", DIAGNOSTICS), ("Help", HELP)):
                self.at(window, width, height, page)
                found += self.problems(window.views[page], window, f"{name}@{width}")
        self.assertEqual(found, [], "\n" + "\n".join(dict.fromkeys(found)))


class WorldsLayoutTests(Scenes):
    def test_every_row_state_fits_at_every_width(self):
        window, view = self.worlds_window()
        found = []
        for width, height in SIZES:
            self.at(window, width, height, WORLDS)
            view.signature = None
            view.refresh()
            self.pump()
            found += self.problems(view, window, f"Worlds@{width}")
        self.assertEqual(found, [], "\n" + "\n".join(dict.fromkeys(found)))

    def test_the_start_and_ready_cards_fit_at_every_width(self):
        from sharever_connect.server_preparation import Progress
        from sharever_connect.views.ready_host import COPIED, MODS
        window, view = self.worlds_window()
        hosting = window.ctx.hosting
        found = []
        for width, height in SIZES:
            self.at(window, width, height, WORLDS)
            hosting.web_kind = "world.prepare"
            hosting.web_progress = Progress("Mod 2 of 5: Checking for updates", 2, 5, "Structures Plus (S+)")
            view.web.started_here = ("Crew Island", time.monotonic() - 70, "STOPPED")
            view.refresh_steps()
            self.pump()
            found += self.problems(view, window, f"start card@{width}")
            hosting.web_kind = hosting.web_progress = None
            view.web.started_here = None
            view.web.start_failure = {"world": ROWS[0], "name": "Crew Island", "step": 1, "at": time.time(),
                                      "reason": "Steam couldn’t download mod 731604991. Check that it’s still "
                                                "public on the Steam Workshop, then try again."}
            view.refresh_steps()
            self.pump()
            found += self.problems(view, window, f"failed start card@{width}")
            view.web.start_failure = None
            view.refresh_steps()
            ready = view.ready_host
            key = world_id(6)
            ready.runs[key] = {"world": ROWS[5], "latest": None, "mods_asked": True}
            ready._set(key, "working", MODS)
            self.pump()
            found += self.problems(view, window, f"ready card@{width}")
            ready.runs.clear()
            ready._fail(key, COPIED, "Anna’s PC is offline, so the newest save can’t come over right now.")
            self.pump()
            found += self.problems(view, window, f"failed ready card@{width}")
            ready.dismiss(key)
        self.assertEqual(found, [], "\n" + "\n".join(dict.fromkeys(found)))

    def test_no_row_says_the_same_thing_twice(self):
        window, view = self.worlds_window()
        self.at(window, 1280, 800, WORLDS)
        found = []
        for index in range(view.list_layout.count()):
            row = view.list_layout.itemAt(index).widget()
            if row is None or not row.isVisible():
                continue
            texts = [QLabel.text(item) for item in row.findChildren(QLabel) if item.isVisible() and QLabel.text(item)]
            repeated = {text for text in texts if texts.count(text) > 1}
            if repeated:
                found.append(f"{row.accessibleName() or index}: {sorted(repeated)}")
        self.assertEqual(found, [], "\n" + "\n".join(dict.fromkeys(found)))


class RowRoomTests(Scenes):
    def pill_and_title(self, view, name):
        from sharever_connect.components import Pill
        for index in range(view.list_layout.count()):
            row = view.list_layout.itemAt(index).widget()
            titles = [item for item in row.findChildren(QLabel) if QLabel.text(item) == name] if row else []
            if titles:
                return [p for p in row.findChildren(Pill) if p.isVisible()][0], titles[0]
        raise AssertionError(name)

    def test_the_state_stands_on_the_picture_and_the_name_has_its_line(self):
        window, view = self.worlds_window()
        for width, height in SIZES:
            self.at(window, width, height, WORLDS)
            view.signature = None
            view.refresh()
            self.pump()
            # 0.5.6: the state tag sits on the picture, above the name; a name with too little room ends in "…" and
            # is whole in its tooltip.
            for name in ("Ragnarok Weekend", "Valguero Long Name Server For The Whole Crew"):
                pill, title = self.pill_and_title(view, name)
                self.assertGreaterEqual(title.width(), 72, f"the name has no room at {width}px")
                self.assertLess(pill.mapTo(window, QPoint(0, pill.height())).y(), title.mapTo(window, QPoint(0, 0)).y(),
                                f"the tag covers the name at {width}px")
                cut = title.shown_text() != name
                self.assertEqual(title.toolTip(), name if cut else "")


class DialogLayoutTests(Scenes):
    def test_dialogs_fit_the_screen_and_their_content(self):
        from sharever_connect.ark_worlds import World
        from sharever_connect.views.worlds import AccessDialog, ModsDialog
        from sharever_connect.world_access import Access
        window, _ = self.worlds_window()
        self.at(window, 1280, 800)
        world = World("6f1c3f8e000040008000000000000001", "TheIsland", "Crew Island", "x", True, studio=True)
        mods = [("731604991", "Structures Plus (S+)"), ("1404697612", None), ("889745138", "Awesome Spyglass!")]
        screen = QApplication.primaryScreen().availableGeometry()
        found = []
        for name, dialog in (("Server password and players", AccessDialog(window, world, Access(max_players=10))),
                             ("Mods", ModsDialog(window, world, mods))):
            dialog.show()
            self.pump()
            if dialog.height() > screen.height() * 0.9:
                found.append(f"{name} is {dialog.height()}px tall")
            if dialog.width() > max(640, dialog.minimumWidth()) + 1:
                found.append(f"{name} is {dialog.width()}px wide")
            if dialog.height() > dialog.layout().totalHeightForWidth(dialog.width()) + 24:
                found.append(f"{name} has {dialog.height() - dialog.layout().totalHeightForWidth(dialog.width())}px "
                             "of empty space")
            found += self.problems(dialog, dialog, name)
            dialog.hide()
            dialog.deleteLater()
        self.assertEqual(found, [], "\n" + "\n".join(dict.fromkeys(found)))


if __name__ == "__main__":
    unittest.main()


class StartCardWordsTests(test_social.QtCase):
    """The start card names mods by name, counts them on its bar, and never shows a bar that just spins."""

    def test_numbered_mod_progress_counts_on_the_bar(self):
        from sharever_connect.ark_studio import numbered
        from sharever_connect.server_preparation import Progress
        seen = []
        numbered(seen.append, 2, 5)(Progress("Checking for updates", detail="731604991"))
        self.assertEqual((seen[0].stage, seen[0].done, seen[0].total), ("Mod 2 of 5: Checking for updates", 1, 5))

    def test_the_mod_is_named_not_numbered(self):
        from types import SimpleNamespace
        from sharever_connect.server_preparation import Progress
        from sharever_connect.views.start_steps import MODS, current_step
        hosting = SimpleNamespace(evidence=None, web_kind="world.prepare",
                                  web_progress=Progress("Mod 2 of 5: Checking for updates", 1, 5, "731604991"))
        ctx = SimpleNamespace(hosting=hosting, client_mods=SimpleNamespace(title=lambda n: "Structures Plus (S+)"),
                              preparation=None)
        step, detail, done, total = current_step(ctx)
        self.assertEqual(step, MODS)
        self.assertEqual(detail, "Mod 2 of 5: Checking for updates · Structures Plus (S+)")
        ctx.client_mods = SimpleNamespace(title=lambda n: "")
        self.assertEqual(current_step(ctx)[1], "Mod 2 of 5: Checking for updates · Mod 731604991")

    def test_no_known_amount_means_no_bar(self):
        from sharever_connect.views.start_steps import FILES, StartSteps
        steps = StartSteps()
        steps.set("Starting Crew Island", (FILES, "Checking the server files", None, None))
        self.assertTrue(steps.bar.isHidden())
        steps.set("Starting Crew Island", (FILES, "Mod 2 of 5", 1, 5))
        self.assertFalse(steps.bar.isHidden())
        self.assertEqual(steps.bar.value(), 200)

    def test_step_names_stay_on_one_line(self):
        from PySide6.QtGui import QFont, QFontMetrics
        from sharever_connect.views.ready_host import PLACES, STEPS as READY
        from sharever_connect.views.start_steps import StartSteps
        for steps in (StartSteps(), StartSteps(steps=READY, places=PLACES)):
            self.assertEqual(len(steps.states), len(steps.steps_def))
            steps.widget.resize(620, 600)   # the narrowest page: a 900 px window
            steps.widget.show()
            self.app.processEvents()
            font = QFont(steps.track.font())
            font.setPixelSize(12)
            font.setWeight(QFont.Weight.DemiBold)
            for place in steps.states:
                self.assertLess(QFontMetrics(font).horizontalAdvance(place.name),
                                steps.track.width() / len(steps.states) - 6, f"“{place.name}” touches the next one")
            for index, (name, _tip) in enumerate(steps.steps_def):
                steps.set("Starting", (index, "", None, None))
                self.app.processEvents()
                one_line = steps.now_name.metrics().horizontalAdvance(name) + steps.now_name.room()
                self.assertGreaterEqual(steps.now_name.width(), one_line, f"“{name}” wraps")
            steps.widget.hide()

    def test_hinted_words_at_their_own_width_are_one_line(self):
        from sharever_connect.components import HintedText
        for text in ("Applying world settings", "Getting ready", "Server files ready", "This PC can host"):
            words = HintedText(text, "tip", "body")
            words.resize(words.sizeHint().width(), 40)
            words.show()
            self.app.processEvents()
            self.assertEqual(len(words.lines), 1, f"“{text}” wraps at its own size hint")
            words.hide()


class AboutDialogTests(Scenes):
    def test_about_this_world_lists_its_mods_and_keeps_short_facts_on_one_line(self):
        import time
        from types import SimpleNamespace
        from sharever_connect.ark_worlds import World
        from sharever_connect.views.worlds import DetailsDialog
        from sharever_connect.world_access import Access
        window, _ = self.worlds_window()
        self.at(window, 1280, 800)
        world = World("6f1c3f8e000040008000000000000001", "TheIsland", "Crew Island", "x", True, studio=True)
        hosting = SimpleNamespace(world_access=lambda w: Access(password="secret1", max_players=10),
                                  world_facts=lambda w: {"saved": time.time() - 600, "size": 1_250_000_000,
                                                         "backups": 6},
                                  world_mods=lambda w: [("731604991", "Structures Plus (S+)"), ("889745138", None)])
        ctx = SimpleNamespace(hosting=hosting, crew=None)
        dialog = DetailsDialog(window, ctx, world)
        dialog.show()
        self.pump()
        shown = [w.text() for w in dialog.findChildren(QLabel) if w.isVisible()]
        self.assertTrue(any("Structures Plus (S+)" in text for text in shown), "the mods are listed")
        self.assertTrue(any("889745138" in text for text in shown))
        saved = next(w for w in dialog.findChildren(QLabel) if w.isVisible() and "min ago" in w.text())
        self.assertLess(saved.height(), saved.fontMetrics().height() * 2, f"“{saved.text()}” wraps")
        self.assertEqual(self.problems(dialog, dialog, "About this world"), [])
        dialog.hide()
        dialog.deleteLater()


class SettingRowSpacingTests(Scenes):
    def test_a_setting_keeps_its_help_right_under_its_title(self):
        from sharever_connect.components import SettingRow
        window = self.parity_window()
        window.ui.guide_closed = True
        found = []
        for width, height in SIZES:
            self.at(window, width, height, SETTINGS)
            page = window.views[SETTINGS]   # more room than the page needs, as in a tall window
            page.resize(page.width(), max(page.height(), page.sizeHint().height()) + 600)
            self.pump()
            for row in window.views[SETTINGS].findChildren(SettingRow):
                if not (row.isVisible() and row.detail.isVisible()):
                    continue
                gap = row.detail.geometry().top() - row.title.geometry().bottom()
                if gap > 6:
                    found.append(f"{row.title.text()}@{width}: {gap}px between title and help")
                for text in (row.title, row.detail):
                    spare = text.height() - text.heightForWidth(text.width())
                    if spare > 3 and not text.alignment() & Qt.AlignmentFlag.AlignTop:
                        found.append(f"“{text.text()[:30]}”@{width}: {spare}px of empty space around it")
        self.assertEqual(found, [], "\n" + "\n".join(dict.fromkeys(found)))

    def test_a_taller_row_keeps_title_and_help_together(self):
        from sharever_connect.components import SettingRow, Toggle
        row = SettingRow("Notifications", "On by default. When on, Windows tells you when a world is ready.", Toggle("Notifications"))
        row.resize(700, 160)
        row.show()
        self.pump()
        self.assertLessEqual(row.detail.geometry().top() - row.title.geometry().bottom(), 6)
        row.hide()
