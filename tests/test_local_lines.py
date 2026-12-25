"""Lines that live only on this PC (22 Dec, the owner: "One thing needs a look … but what exactly, and how do I fix
it?"). The World settings row says how many settings of which mod or kind are only in the save, as a tip and not as a
fault; Keep with the world sends them to the world's INI override fields at its revision (a fake server only);
Leave them as they are ends the tip for exactly these lines. And All checks' two columns keep each row's title and
detail together. Nothing here touches a real install, INI or sharever.app."""
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from sharever_connect import travel
from sharever_connect.social_qt import PARITY_ERRORS
from sharever_connect.views import diagnostics, local_lines
from tests.test_handover import WORLD_ID
from tests.test_travel_ini import applied

SECTION = "/Game/PrimalEarth/CoreBlueprints/TestGameMode.TestGameMode_C"
CRATES = ([f"SupplyCrate_Level{n:02d}_C" for n in range(9)] + [f"DinoDropInventoryComponent_Boss{n}_C" for n in range(6)]
          + ["PrimalInventoryBP_GenericFishing_C"])


def crate_line(name, pad=500):
    """One ConfigOverrideSupplyCrateItems line like the owner's (630-665 characters)."""
    items = ",".join(f'(ItemClassStrings=("PrimalItem_{name}_{n}_C"),ItemsWeights=(1.0),MinQuantity=1,MaxQuantity=2)'
                     for n in range(pad // 90 + 1))
    return (f'ConfigOverrideSupplyCrateItems=(SupplyCrateClassString="{name}",MinItemSets=1,MaxItemSets=2,'
            f"ItemSets=((MinNumItems=1,MaxNumItems=3,ItemEntries=({items}))))")


OWNERS_GUS = "[ServerSettings]\nXPMultiplier=2\n[" + SECTION + "]\n" + "".join(crate_line(n) + "\n" for n in CRATES)
SERVER_OWNED = [[["ServerSettings", "XPMultiplier", [], ["2"]]], []]
STOPPED = SimpleNamespace(status=lambda: ("Stopped", "neutral", None), running=False, world_title=lambda: "")


def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    QApplication.processEvents()
    return condition()


class TempInstall(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)


class WordsTests(TempInstall):
    def test_the_owners_lines_in_short_words(self):
        applied(self.root, OWNERS_GUS, "", owned=SERVER_OWNED)
        report = travel.local_lines(self.root)
        self.assertEqual(report.count, 16)
        self.assertEqual(report.files, ("GameUserSettings.ini",))
        self.assertEqual(travel.local_lines_words(report, "Test3"),
                         "16 settings for loot tables are only in the save of Test3. A friend with an older Connect hosts "
                         "without them.")

    def test_whole_lines_never_the_cut_cross_check(self):
        long = crate_line("SupplyCrate_Cave_C", pad=1500)
        self.assertGreater(len(long), 1000)
        applied(self.root, f"[{SECTION}]\n{long}\n", "", owned=SERVER_OWNED)
        report = travel.local_lines(self.root)
        self.assertEqual(f"{report.entries[0][2]}={report.entries[0][3]}", long)
        self.assertLessEqual(len(travel.local_only(self.root, WORLD_ID)[0]), 1000, "the cross-check stays cut")

    def test_groups_by_kind_with_plain_names_and_by_mod(self):
        entries = [(1, "/script/shootergame.shootergamemode", "ConfigOverrideItemMaxQuantity",
                    '(ItemClassString="PrimalItemResource_Stone_C",Quantity=(MaxItemQuantity=1000))')] * 3 + [
            (1, "/script/shootergame.shootergamemode", "HarvestResourceItemAmountClassMultipliers",
             '(ClassName="PrimalItemResource_Wood_C",Multiplier=2.0)'),
            (0, "AwesomeTeleporters", "TeleportCooldown", "30"),
            (1, "/script/shootergame.shootergamemode", "ConfigOverrideSomethingNew", '(ClassName="X")')]
        self.assertEqual(travel.local_groups(entries), [
            (3, "stack sizes"), (1, "resource multipliers"), (1, "AwesomeTeleporters"),
            (1, "ConfigOverrideSomethingNew")])
        report = travel.LocalLines("w", tuple(entries), travel.fingerprint(entries))
        self.assertEqual(travel.local_lines_words(report, "Test3"),
                         "6 settings for stack sizes, resource multipliers, AwesomeTeleporters and 1 more are only in the "
                         "save of Test3. A friend with an older Connect hosts without them.")
        one = travel.LocalLines("w", tuple(entries[3:4]), "x" * 64)
        self.assertEqual(travel.local_lines_words(one, "Test3"),
                         "1 setting for resource multipliers is only in the save of Test3. A friend with an older Connect "
                         "hosts without it.")

    def test_a_mods_own_section_is_named_by_the_mod_never_by_its_path(self):
        """25 Dec, the owner's PC: "16 × /Game/Mods/Primal_Fear/TestGameMode_Primal_Fear.TestGameMode_Primal_Fear_C mod
        settings", broken in the middle of a word."""
        path = "/Game/Mods/Primal_Fear/TestGameMode_Primal_Fear.TestGameMode_Primal_Fear_C"
        report = travel.LocalLines("w", ((0, path, "Anything", "1"),) * 16, "x" * 64)
        self.assertEqual(travel.local_lines_words(report, "Test3"),
                         "16 settings for Primal Fear are only in the save of Test3. A friend with an older Connect hosts "
                         "without them.")
        for section, name in ((path.casefold(), "primal fear"), ("/Game/Mods/1234567/Thing.Thing_C", "a mod"),
                              ("/Game/Mods/Super_Mod", "Super Mod"), ("DinoStorage2", "DinoStorage2"),
                              ("/Script/SomeMod.Settings", "SomeMod"), ("731604991", "a mod")):
            self.assertEqual(travel.line_name(section, "Key"), name)
        self.assertEqual(travel.line_name("ServerSettings", "+ItemStatClamps"), "item stat limits")

class FingerprintTests(TempInstall):
    def test_the_same_lines_in_another_order_are_the_same_a_change_is_not(self):
        a = [(0, "S", "K", "1"), (0, "S", "K", "2")]
        self.assertEqual(travel.fingerprint(a), travel.fingerprint(list(reversed(a))))
        self.assertNotEqual(travel.fingerprint(a), travel.fingerprint([(0, "S", "K", "1"), (0, "S", "K", "3")]))
        self.assertNotEqual(travel.fingerprint(a), travel.fingerprint([(1, "S", "K", "1"), (1, "S", "K", "2")]))

    def test_leave_on_this_pc_silences_exactly_these_lines(self):
        applied(self.root, OWNERS_GUS, "", owned=SERVER_OWNED)
        report = travel.local_lines(self.root)
        travel.settle_local(self.root, report.world_id, report.fingerprint, "left")
        self.assertTrue(travel.local_lines(self.root).silenced)
        self.assertIsNone(diagnostics.world_settings_tip(None, travel.local_lines(self.root)))
        self.assertTrue((self.root / "studio" / f"local-lines-{WORLD_ID}.json").is_file(), "next to the travel state")
        changed = OWNERS_GUS.replace("MaxItemSets=2", "MaxItemSets=3", 1)
        applied(self.root, changed, "", owned=SERVER_OWNED)
        self.assertFalse(travel.local_lines(self.root).silenced, "a change brings them up again")
        with self.assertRaises(ValueError):
            travel.settle_local(self.root, WORLD_ID, "short", "left")


class RuleTests(unittest.TestCase):
    def test_sharever_apps_rules_are_checked_before_sending(self):
        problem = travel.line_problem
        for key in ("ServerPassword", "ServerAdminPassword", "SpectatorPassword", "RCONEnabled", "RCONPort"):
            self.assertEqual(problem(0, "ServerSettings", key, "x"), "passwords and RCON settings never go to "
                                                                     "Sharever")
        self.assertEqual(problem(0, "ServerSettings", "BanListURL", "x"),
                         "settings that hold a web address never go to Sharever")
        self.assertEqual(problem(0, "MyMod", "Motd", " https://example.test"), "it holds a web address")
        self.assertEqual(problem(0, "ServerSettings", "Port", "7777"), "the host sets it itself")
        self.assertEqual(problem(1, "X", "Rows", "(A=1"), "its value isn’t complete")
        self.assertIsNone(problem(0, SECTION, "ConfigOverrideSupplyCrateItems", '(SupplyCrateClassString="X")'))

    def test_merge_into_the_servers_text_once_within_the_limit(self):
        entries = [(0, SECTION, "ConfigOverrideSupplyCrateItems", '(SupplyCrateClassString="A")'),
                   (0, SECTION, "ConfigOverrideSupplyCrateItems", '(SupplyCrateClassString="B")'),
                   (0, "ServerSettings", "BanListURL", "x"),
                   (1, "/script/shootergame.shootergamemode", "ConfigOverrideItemMaxQuantity",
                    '(ItemClassString="Stone",Quantity=(MaxItemQuantity=500))')]
        current = (f"[ServerSettings]\r\nFoo=1\r\n[{SECTION}]\r\n"
                   'ConfigOverrideSupplyCrateItems=(SupplyCrateClassString="A")\r\n', "")
        plan = travel.keep_plan(entries, current)
        self.assertEqual(plan["already"], 1, "a line already there isn't added twice")
        self.assertEqual([entry[3] for entry in plan["kept"]], ['(SupplyCrateClassString="B")', entries[3][3]])
        self.assertEqual(plan["left_out"], [(entries[2], "settings that hold a web address never go to Sharever")])
        self.assertEqual(plan["fields"]["iniOverrides"],
                         f"[ServerSettings]\r\nFoo=1\r\n[{SECTION}]\r\n"
                         'ConfigOverrideSupplyCrateItems=(SupplyCrateClassString="A")\r\n'
                         'ConfigOverrideSupplyCrateItems=(SupplyCrateClassString="B")\r\n')
        self.assertEqual(plan["fields"]["gameIniOverrides"],
                         f"[/script/shootergame.shootergamemode]\n{entries[3][2]}={entries[3][3]}\n")
        tight = travel.keep_plan(entries[1:2], ("", ""), limit=40)
        self.assertEqual(tight["fields"], {})
        self.assertIn("would be over 40 characters", tight["left_out"][0][1])
        self.assertEqual(travel.keep_plan(entries[:1], current)["fields"], {}, "nothing new: nothing sent")

    def test_the_button_is_offered_only_once_the_server_and_connect_take_the_fields(self):
        self.assertFalse(local_lines.overrides_storable(SimpleNamespace(features=SimpleNamespace(overrides=False))))
        from sharever_connect import parity
        update = parity.V28["worlds/update"]
        schema = dict(update[0], properties={**update[0]["properties"], "iniOverrides": {"type": "string"},
                                             "gameIniOverrides": {"type": "string"}})
        with mock.patch.dict(parity.V28, {"worlds/update": (schema, update[1])}):
            self.assertTrue(local_lines.overrides_storable(SimpleNamespace(features=SimpleNamespace(overrides=True))))
        self.assertLessEqual(local_lines.field_limit(), travel.MAX_FIELD)


class FakeServer:
    """sharever.app's worlds/get and worlds/update for one world, at the social-call level: a stale
    expectedRevision is a 409 (stale_revision), a good one stores the fields and moves the revision on."""
    available = True

    def __init__(self, role="owner", ini="", revision=7):
        self.features = SimpleNamespace(overrides=True)
        self.world = {"worldId": WORLD_ID, "name": "Test3", "revision": revision, "role": role, "canEdit": True,
                      "iniOverrides": ini, "gameIniOverrides": ""}
        self.calls, self.race = [], 0

    def call(self, path, body, then, action):
        self.calls.append((path, dict(body)))
        if path == "worlds/get":
            then(dict(self.world), None, None)
        elif path == "worlds/update":
            if self.race:   # someone else saved in between
                self.race -= 1
                self.world["revision"] += 1
            if body["expectedRevision"] != self.world["revision"]:
                then(None, PARITY_ERRORS["stale_revision"], "stale_revision")
                return True
            self.world.update({key: value for key, value in body.items() if key in travel.OVERRIDE_FIELDS})
            self.world["revision"] += 1
            then({"revision": self.world["revision"]}, None, None)
        return True


class KeepPreviewTests(unittest.TestCase):
    """22 Dec (shot 22): the preview's lines box was 160 px tall for one line, and "1 line … join Island Crew's
    settings". The box is as tall as its lines (up to 160 px, then it scrolls), and the words agree."""

    @classmethod
    def setUpClass(cls):
        from sharever_connect.components import apply_theme
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def plan(self, count):
        return {"kept": [(0, "ServerSettings", f"Key{n}", "2") for n in range(count)], "already": 0, "left_out": []}

    def sheet(self, count):
        from PySide6.QtWidgets import QPlainTextEdit, QWidget
        from sharever_connect.components import Dialog
        shown = []

        def show(dialog):
            QWidget.show(dialog)
            dialog.arrival.finish()
            for _ in range(3):
                QApplication.processEvents()
            shown.append((dialog, dialog.findChild(QPlainTextEdit)))
            dialog.hide()
            return 0

        owner = SimpleNamespace(window=lambda: None, world="Island Crew")
        with mock.patch.object(Dialog, "exec", show):
            local_lines.LocalLinesPanel.preview(owner, SimpleNamespace(secrets=()), self.plan(count))
        dialog, box = shown[0]
        self.addCleanup(dialog.deleteLater)
        return dialog, box

    def test_one_line_joins_and_more_join(self):
        report = SimpleNamespace()
        one = local_lines.keep_words(report, self.plan(1), "Island Crew")
        self.assertEqual(one, "Every PC that hosts Island Crew then uses this setting.")
        two = local_lines.keep_words(report, self.plan(2), "Island Crew")
        self.assertEqual(two, "Every PC that hosts Island Crew then uses these 2 settings.")
        self.assertTrue(local_lines.keep_words(report, {**self.plan(2), "already": 1}, "X").endswith(" 1 is already there."))

    def test_the_lines_box_is_as_tall_as_its_lines(self):
        _dialog, one = self.sheet(1)
        self.assertLess(one.height(), 60, "one line: a short box")
        self.assertEqual(one.verticalScrollBar().maximum(), 0, "and nothing to scroll")
        _dialog, three = self.sheet(3)
        self.assertGreater(three.height(), one.height())
        self.assertEqual(three.verticalScrollBar().maximum(), 0)
        _dialog, many = self.sheet(40)
        self.assertEqual(many.height(), 160, "many lines: the box at its most, and they scroll")
        self.assertGreater(many.verticalScrollBar().maximum(), 0)


class DiagnosticsRowTests(TempInstall):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def view(self, server):
        applied(self.root, OWNERS_GUS, "", owned=SERVER_OWNED)
        self.toasts = []
        log = SimpleNamespace(worlds={}, live=False, title=lambda w: "Test3", last=lambda w: None)
        crew = SimpleNamespace(available=True, log=log, reports=None, sender=None, install=lambda: self.root)
        ctx = SimpleNamespace(hosting=None, preparation=None, device=None, view=STOPPED, crew=crew, social=server,
                              diagnostics=SimpleNamespace(sink=None), toast=lambda *a: self.toasts.append(a))
        windows = mock.patch.object(diagnostics, "windows_supported", lambda: True)   # the same on any PC
        windows.start()
        self.addCleanup(windows.stop)
        view = diagnostics.DiagnosticsView(ctx)
        self.addCleanup(view.deleteLater)
        view.resize(1100, 900)
        view.show()
        self.assertTrue(wait_for(lambda: view.local_panel.isVisible()), "the actions show under the row")
        return view

    def tip(self, view):
        return next((result for result in view.results if result[0] == diagnostics.WORLD_SETTINGS), None)

    def test_the_row_says_it_short_and_show_settings_reveals_them(self):
        with mock.patch.object(local_lines, "overrides_storable", lambda social: True):
            view = self.view(FakeServer())
        title, detail, tone = self.tip(view)
        self.assertEqual(tone, "neutral", "25 Dec, the owner: \"?\". A tip is no fault")
        self.assertTrue(detail.startswith("16 settings for loot tables are only in the save of Test3."), detail)
        self.assertEqual(view.headline.text(), "Everything looks good")
        self.assertTrue(view.glance()[2], "and Settings' tile says the PC is fine")
        self.assertEqual(next(result for result in view.results if result[0] == "Save copies")[2], "neutral")
        panel = view.local_panel
        self.assertIs(view.problem_rows[0].attached, panel)
        self.assertTrue(panel.keep.isVisible(), "the owner, and the server stores the lines")
        self.assertFalse(panel.lines.isVisible())
        panel.toggle.click()
        self.assertTrue(panel.lines.isVisible())
        self.assertEqual(panel.toggle.text(), "Hide settings")
        self.assertIn(crate_line(CRATES[0]), panel.lines.toPlainText())
        self.assertEqual(len(panel.lines.toPlainText().splitlines()), 16)
        from PySide6.QtCore import Qt
        for control in (panel.keep, panel.leave, panel.toggle):
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_leave_on_this_pc_silences_it(self):
        view = self.view(FakeServer())
        view.local_panel.leave.click()
        self.assertTrue(wait_for(lambda: self.tip(view) is None))
        self.assertFalse(any(result[2] == "warning" for result in view.results), view.results)
        self.assertFalse(view.local_panel.isVisible())
        self.assertEqual(self.toasts[-1][0], "Left as they are")

    def test_keep_with_the_world_sends_the_merged_fields_at_the_revision(self):
        server = FakeServer(ini="[ServerSettings]\nFoo=1\n")
        with mock.patch.object(local_lines, "overrides_storable", lambda social: True):
            view = self.view(server)
            panel = view.local_panel
            previews = []
            with mock.patch.object(local_lines.LocalLinesPanel, "preview",
                                   lambda self, report, plan: previews.append(plan) or True):
                panel.keep.click()
                self.assertTrue(wait_for(lambda: any(path == "worlds/update" for path, _ in server.calls)))
        update = [body for path, body in server.calls if path == "worlds/update"]
        self.assertEqual(len(update), 1)
        expected = "[ServerSettings]\nFoo=1\n\n[" + SECTION + "]\n" + "".join(crate_line(n) + "\n" for n in CRATES)
        self.assertEqual(update[0], {"worldId": WORLD_ID, "expectedRevision": 7, "iniOverrides": expected})
        self.assertEqual(len(previews[0]["kept"]), 16)
        self.assertTrue(wait_for(lambda: self.tip(view) is None), "the lines are the world's now: the tip goes")
        self.assertEqual(self.toasts[-1][0], "Kept with the world")
        self.assertEqual(travel.local_lines(self.root).silenced, True)

    def test_a_real_fault_stands_above_the_tip(self):
        view = self.view(FakeServer())
        with mock.patch.object(view, "checks", return_value=[self.tip(view), ("Free space", "Low", "warning")]):
            view.refresh()
        self.assertEqual(view.headline.text(), "One thing needs a look")
        self.assertEqual([row.title.text() for row in view.problem_rows if row.isVisible()],
                         ["Free space", diagnostics.WORLD_SETTINGS])
        self.assertIs(view.problem_rows[1].attached, view.local_panel)

    def test_a_stale_revision_reads_the_world_again_and_says_so(self):
        server = FakeServer()
        server.race = 1
        with mock.patch.object(local_lines, "overrides_storable", lambda social: True):
            view = self.view(server)
            panel = view.local_panel
            with mock.patch.object(local_lines.LocalLinesPanel, "preview", lambda *a: True):
                panel.keep.click()
                self.assertTrue(wait_for(lambda: panel.why.text() == local_lines.STALE))
                self.assertEqual([path for path, _ in server.calls][-3:], ["worlds/get", "worlds/update",
                                                                           "worlds/get"])
                self.assertTrue(panel.keep.isEnabled())
                self.assertFalse(travel.local_lines(self.root).silenced, "nothing kept yet")
                panel.keep.click()   # the next press uses the new revision
                self.assertTrue(wait_for(lambda: server.world["iniOverrides"] != ""))
        self.assertEqual([body["expectedRevision"] for path, body in server.calls if path == "worlds/update"], [7, 8])

    def test_not_the_owner_or_no_server_support_says_why_and_offers_no_button(self):
        with mock.patch.object(local_lines, "overrides_storable", lambda social: True):
            view = self.view(FakeServer(role="admin"))
        self.assertFalse(view.local_panel.keep.isVisible())
        self.assertEqual(view.local_panel.why.text(), local_lines.NOT_OWNER)
        view = self.view(FakeServer())   # today's parity schema refuses the fields: not offered
        with mock.patch.object(local_lines, "overrides_storable", lambda social: False):
            view.local_panel.check_access()
        self.assertFalse(view.local_panel.keep.isVisible())
        self.assertEqual(view.local_panel.why.text(), local_lines.NOT_YET)
        self.assertTrue(view.local_panel.leave.isVisible(), "leaving them here is always possible")


class GridAlignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_short_row_stays_at_the_top_beside_a_tall_one(self):
        ctx = SimpleNamespace(hosting=None, preparation=None, device=None, view=STOPPED, crew=None, social=None,
                              diagnostics=SimpleNamespace(sink=None), toast=lambda *a: None)
        view = diagnostics.DiagnosticsView(ctx)
        self.addCleanup(view.deleteLater)
        view.refresh_soon = lambda *_: None   # the rows below stay as set here
        view.resize(1100, 900)
        view.show()
        view.all_checks.set_expanded(True, animate=False)
        tall, short = view.rows[0], view.rows[1]
        tall.set("Saves and backups", "A long detail. " * 40, "warning")   # a problem says all of it
        short.set("Sharever Network", "Running · 0.4.9", "success")
        tall.show()
        short.show()
        wait_for(lambda: False, 0.2)
        self.assertGreater(tall.detail.height(), short.detail.height() + 20)
        self.assertEqual(tall.y(), short.y(), "both start at the row's top")
        top = lambda row, part: part.mapTo(view, QPoint(0, 0)).y()
        self.assertEqual(top(tall, tall.title), top(short, short.title), "titles on one line across the pair")
        gap = short.detail.y() - (short.title.y() + short.title.height())
        self.assertLessEqual(gap, 4, "title and detail together")
        line = short.title.fontMetrics().lineSpacing()
        mark = short.mark.geometry().center().y()
        self.assertLessEqual(abs(mark - (short.title.y() + line / 2)), 2, "the mark is centred on the title line")


class ScrollCornerTests(unittest.TestCase):
    def test_where_the_two_bars_meet_is_the_boxs_own_colour(self):
        """22 Dec (shot 12): the lines box showed a faint unstyled square where its two scroll bars meet. The app's
        style gives every scroll area's corner the box's own look."""
        from sharever_connect.components import apply_theme
        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        box = local_lines.lines_box(crate_line(CRATES[0]) * 2 + "\n" + "\n".join(CRATES * 3), 160)
        box.resize(500, 160)
        box.show()
        self.addCleanup(box.deleteLater)
        for _ in range(3):
            app.processEvents()
        across, down = box.horizontalScrollBar(), box.verticalScrollBar()
        self.assertTrue(across.isVisible() and down.isVisible(), "both bars show")
        picture = box.grab().toImage()
        left, top = down.mapTo(box, QPoint(0, 0)).x(), across.mapTo(box, QPoint(0, 0)).y()
        corner = {picture.pixelColor(x, y).name() for x in range(left, left + down.width())
                  for y in range(top, top + across.height())}
        track = picture.pixelColor(left - 3, top + across.height() // 2).name()   # the bar's own track beside it
        self.assertEqual(corner, {track}, "the corner is plain, as the track beside it")


if __name__ == "__main__":
    unittest.main()
