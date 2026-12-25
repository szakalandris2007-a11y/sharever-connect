"""A mod's details sheet (board M02; 22 Dec, the owner: the old Details "is nothing") and faster Workshop pictures.

The sheet shows only what is known, reads the lookup once as it opens, says "Up to date" only for the newest copy
on this PC, adds the mods a mod needs with it (and says so), closes on Esc and the mouse's back button, and opens
from every place a mod row is. Pictures download at most six at once, come from memory or disk on a repeat, and
arrive inside the 8 ms frame budget. Only the local fakes answer; nothing reaches the network."""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QVBoxLayout, QWidget

from sharever_connect import background, mod_pictures, mods_api
from sharever_connect import workshop_search as ws
from sharever_connect.components import Dialog, apply_theme
from sharever_connect.mods_api import Finding, ModEntry
from sharever_connect.views import mod_sheet, mods_browse, mods_builder, mods_doctor, mods_list, mods_page
from sharever_connect.views import workshop_results as wr
from sharever_connect.workshop_search import WorkshopItem
from tests.fake_mods_server import FakeModsServer
from tests.test_mod_pictures import png

APP = QApplication.instance() or QApplication([])
EXTINCTION = "1681125667"   # Primal Fear Extinction Expansion: Connect's mod notes know it (3 settings)
PRIMAL, ETERNAL = "839162288", "893735676"
DAY = 86400
NOW = 1_766_400_000.0


def now(owner, key, work, done):
    done(work())


def full_item(**changes):
    item = WorkshopItem(EXTINCTION, "Primal Fear Extinction Expansion", "Pikkon38", 250_000, 380 * 1024**2,
                        int(NOW - 10 * DAY), "https://images.steamusercontent.com/ugc/1/x/",
                        tags=("Creatures", "Mod"), votes_up=900, votes_down=100, vote_score=0.9,
                        created=int(NOW - 900 * DAY), lifetime_subscribers=400_000, favorites=12_000,
                        lifetime_favorites=15_000, views=2_000_000,
                        summary="Adds the Primal Fear tiers to the creatures of Extinction.",
                        description="Adds the Primal Fear tiers to the creatures of Extinction.",
                        requires=(PRIMAL,))
    return mods_api_replace(item, **changes)


def mods_api_replace(item, **changes):
    from dataclasses import replace
    return replace(item, **changes)


class Lookup:
    """mods/lookup as the sheet's provider answers it, each ask kept."""

    def __init__(self, items=()):
        self.known = {item.id: item for item in items}
        self.asked = []

    def items(self, ids):
        self.asked.append(list(ids))
        return {mod_id: self.known[mod_id] for mod_id in ids if mod_id in self.known}


class SheetBase(unittest.TestCase):
    def setUp(self):
        # Runs last: what this test made and gave to deleteLater goes now, not at the next test's first event loop.
        # Only deleteLater left its pages, sheets and hosts on screen (a test runs no event loop of its own), and the
        # first later test that waited deleted them all inside its page fade: a 30 ms frame the clock remembered for
        # that window size, which slowed the folds of test_every_fold (22 Dec, test_add_needs runs before it).
        self.addCleanup(APP.sendPostedEvents, None, QEvent.Type.DeferredDelete.value)
        apply_theme(APP)
        APP.setProperty("reduceMotion", True)   # the slide is its own test
        self.addCleanup(APP.setProperty, "reduceMotion", False)
        for target in (mod_sheet, mods_page):
            patcher = mock.patch.object(target, "read_later", now)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.host = QWidget()
        self.host.resize(1100, 800)
        self.host.show()
        self.addCleanup(self.host.deleteLater)
        self.pictures = mock.MagicMock()
        self.pictures.cached.return_value = None
        self.toasts = []

    def sheet(self, item, lookup=None, **actions):
        actions.setdefault("pictures", self.pictures)
        actions.setdefault("toast", lambda title, body="": self.toasts.append((title, body)))
        sheet = mod_sheet.ModSheet(self.host, item, mod_sheet.SheetActions(workshop=lookup or Lookup(), **actions),
                                   clock=lambda: NOW)
        sheet.open()
        self.addCleanup(lambda: sheet.close_sheet() if not sheet.closing else None)
        return sheet

    @staticmethod
    def texts(widget):
        return [child.text() for child in widget.findChildren(QLabel) if child.text() and child.isVisibleTo(widget)]


class WhatItShows(SheetBase):
    def test_every_field_present_is_shown(self):
        needed = WorkshopItem(PRIMAL, "Primal Fear")
        full = full_item(description="Adds the Primal Fear tiers to the creatures of Extinction.\n\n"
                                     "Every tier from Toxic up to Primal, new bosses and their items.")
        mod_sheet.remember_doctor(SimpleNamespace(findings=(Finding(
            "documented_conflict", "rules", (EXTINCTION,), "Only for the Extinction map", "Others don’t spawn it.",
            None, ()),)), [ModEntry(EXTINCTION, "")], now=time.time())
        self.addCleanup(mod_sheet._doctor.clear)
        sheet = self.sheet(WorkshopItem(EXTINCTION, "Primal Fear Extinction Expansion", requires=(PRIMAL,)),
                           Lookup([full, needed]), installed=lambda mod_id: mod_id == PRIMAL,
                           in_lists=lambda mod_id: ["Weekend"] if mod_id == EXTINCTION else [],
                           add_to_list=lambda *a: None, add_to_world=lambda *a: None, doctor=lambda *a: None)
        words = self.texts(sheet)
        self.assertEqual(sheet.heading.text(), "Primal Fear Extinction Expansion")
        self.assertIn("by Pikkon38", words)
        self.assertIn("ID 1681125667", words)
        self.assertEqual([chip.text() for chip in sheet.tags.findChildren(QLabel)], ["Creatures"],
                         "Mod is on every mod: no pill")
        self.assertEqual(list(sheet.fact_labels), ["Size", "Updated", "Subscribers", "Rating", "Favorites"])
        self.assertEqual(sheet.fact_labels["Size"][0], "380 MB")
        self.assertEqual(sheet.fact_labels["Updated"][1], "Updated 10 days ago")
        self.assertEqual(sheet.fact_labels["Rating"][1], "1,000 votes")
        self.assertEqual(sheet.findChild(mod_sheet.Stars).halves, 9)   # 0.9 of five stars: four and a half
        self.assertEqual(sheet.about.text(), "Adds the Primal Fear tiers to the creatures of Extinction.")
        self.assertEqual(sheet.read_more.text(), "Read more")
        self.assertEqual(list(sheet.need_rows), [PRIMAL])
        need = self.texts(sheet.need_rows[PRIMAL])
        self.assertIn("Primal Fear", need)
        self.assertIn("Installed", need)
        self.assertFalse(sheet.installed_pill.isVisibleTo(sheet))
        self.assertEqual(sheet.lists_pill.text.text(), "In 1 list of yours")
        self.assertEqual([card.issue for card in sheet.issue_cards], ["Only for the Extinction map", "Load order"])
        self.assertEqual(sheet.settings_line.text.text(), "3 settings you can change in Connect")
        self.assertTrue(sheet.doctor_button.isVisibleTo(sheet))
        self.assertEqual([control.text() for control in (sheet.add_button, sheet.world_button, sheet.steam_button,
                                                         sheet.copy_button)],
                         ["Add to list", "Add to world", "Open on Steam", "Copy ID"])
        self.assertTrue(all(control.focusPolicy() == Qt.FocusPolicy.NoFocus for control in
                            (sheet.add_button, sheet.close_button, sheet.read_more, sheet.doctor_button)))
        self.assertEqual(self.pictures.want.call_args.args[1], [(EXTINCTION, full.preview_url)])

    def test_the_footer_is_one_row_and_copy_id_sits_by_the_id(self):
        """22 Dec (shots 02 and 16): Copy ID wrapped alone onto a second footer row, and half a "NEEDS" heading sat
        right on the buttons at 1024x700. Copy ID is a quiet button beside the ID; the footer is one row with a
        line where the scrolling ends."""
        from PySide6.QtCore import QPoint
        full = full_item()
        for width, height in ((1000, 740), (744, 640)):   # the page a 1280x800 and a 1024x700 window gives it
            with self.subTest(size=(width, height)):
                self.host.resize(width, height)
                sheet = self.sheet(full, Lookup([full]), add_to_list=lambda *a: None, add_to_world=lambda *a: None)
                for _ in range(3):
                    QApplication.processEvents()

                def at(widget):
                    return widget.mapTo(sheet, QPoint(0, 0))

                footer = [sheet.add_button, sheet.world_button, sheet.steam_button]
                self.assertEqual(len({at(control).y() for control in footer}), 1, "one row")
                self.assertLess(at(sheet.copy_button).y(), at(sheet.footer_rule).y(), "not in the footer")
                centre = lambda widget: at(widget).y() + widget.height() // 2   # noqa: E731
                self.assertLessEqual(abs(centre(sheet.copy_button) - centre(sheet.id_line)), 2, "beside the ID")
                self.assertGreater(at(sheet.copy_button).x(), at(sheet.id_line).x() + sheet.id_line.width() - 1)
                rule = sheet.footer_rule
                self.assertTrue(rule.isVisibleTo(sheet))
                self.assertEqual(at(rule).y(), at(sheet.scroll).y() + sheet.scroll.height(),
                                 "the line right where the scrolling ends")
                self.assertLess(at(rule).y(), min(at(control).y() for control in footer))
                sheet.close_sheet()

    def test_needs_never_sit_under_the_footer(self):
        """build22 shot 02: the NEEDS cards looked to run on under the buttons. The footer sits under the scrolled
        part, never over it: scrolled to its end, the last need and everything after it show above the line,
        at both window sizes."""
        from PySide6.QtCore import QPoint
        other = WorkshopItem("731604991", "Structures Plus (S+)")
        full = full_item(requires=(PRIMAL, other.id))
        for width, height in ((1000, 740), (744, 640)):
            with self.subTest(size=(width, height)):
                self.host.resize(width, height)
                sheet = self.sheet(full, Lookup([full, WorkshopItem(PRIMAL, "Primal Fear"), other]),
                                   add_to_list=lambda *a: None, add_to_world=lambda *a: None)
                for _ in range(3):
                    QApplication.processEvents()
                self.assertEqual(list(sheet.need_rows), [PRIMAL, other.id])
                rule_y = sheet.footer_rule.mapTo(sheet, QPoint(0, 0)).y()
                viewport = sheet.scroll.viewport()
                self.assertLessEqual(viewport.mapTo(sheet, QPoint(0, viewport.height())).y(), rule_y,
                                     "the scrolled part ends at the line")
                bar = sheet.scroll.verticalScrollBar()
                bar.setValue(bar.maximum())
                QApplication.processEvents()
                page = sheet.scroll.widget()
                last = sheet.need_rows[other.id]
                bottom = last.mapTo(sheet, QPoint(0, last.height())).y()
                self.assertLessEqual(bottom, rule_y, "the last need shows whole above the line")
                shown = [child for child in page.findChildren(QWidget) if child.isVisibleTo(page)
                         and child.parentWidget() is page]
                lowest = max(child.mapTo(sheet, QPoint(0, child.height())).y() for child in shown)
                self.assertLessEqual(lowest, rule_y, "nothing of the page stays under the footer")
                sheet.close_sheet()

    def test_a_mod_nothing_is_known_about_shows_no_empty_rows(self):
        sheet = self.sheet(WorkshopItem("3000000077", "Test mod"))
        words = self.texts(sheet)
        self.assertEqual(sheet.heading.text(), "Test mod")
        self.assertFalse(sheet.by.isVisibleTo(sheet))
        self.assertIsNone(sheet.tags)
        self.assertIsNone(sheet.facts)
        self.assertIsNone(sheet.about)
        self.assertEqual(sheet.need_rows, {})
        self.assertIsNone(sheet.settings_line)
        self.assertEqual(sheet.issue_cards, [])
        self.assertFalse(sheet.installed_pill.isVisibleTo(sheet))
        self.assertFalse(sheet.lists_pill.isVisibleTo(sheet))
        for gone in ("NEEDS", "SETTINGS", "Read more", "Add to list", "Add to world", "Check with Mod Doctor"):
            self.assertNotIn(gone, words)
        self.assertIn(mod_sheet.NOTHING_KNOWN, words)   # an honest line, never a made-up one
        self.assertFalse(self.pictures.want.called, "no picture address: the puzzle tile stays")

    def test_read_more_reads_the_lookup_once(self):
        lookup = Lookup([full_item(description="Short.\n\n" + "The whole Workshop text. " * 20,
                                   summary="Short.", requires=())])
        sheet = self.sheet(WorkshopItem(EXTINCTION, "Primal Fear Extinction Expansion"), lookup)
        self.assertEqual(sheet.about.text(), "Short.")
        sheet.read_more.click()
        self.assertTrue(sheet.about.text().startswith("Short.\n\nThe whole Workshop text."))
        self.assertEqual(sheet.read_more.text(), "Show less")
        self.assertTrue(sheet.about.labels)
        for line in sheet.about.labels:   # a link in it opens nothing
            self.assertEqual(line.textFormat(), Qt.TextFormat.PlainText)
            self.assertEqual(line.textInteractionFlags(), Qt.TextInteractionFlag.NoTextInteraction)
        sheet.read_more.click()
        self.assertEqual(sheet.about.text(), "Short.")
        self.assertEqual([ids for ids in lookup.asked if EXTINCTION in ids], [[EXTINCTION]])

    def test_the_lookup_runs_off_the_ui_thread(self):
        threads = []
        lookup = Lookup([full_item()])
        lookup.items = lambda ids, ask=lookup.items: (threads.append(threading.current_thread()), ask(ids))[1]
        with mock.patch.object(mod_sheet, "read_later", background.read_later):
            sheet = self.sheet(WorkshopItem(EXTINCTION, "Primal Fear Extinction Expansion"), lookup)
            from tests.test_ui import settle_reads
            settle_reads(APP, 3.0)
        self.assertTrue(threads)
        self.assertTrue(all(thread is not threading.main_thread() for thread in threads))
        self.assertTrue(sheet.loaded)


class UpToDate(unittest.TestCase):
    def test_the_words_under_updated(self):
        updated = NOW - 3 * DAY
        self.assertEqual(mod_sheet.freshness(updated, None, NOW), "Updated 3 days ago")       # not on this PC
        self.assertEqual(mod_sheet.freshness(updated, (NOW - DAY, None), NOW), "Up to date")  # written after
        self.assertEqual(mod_sheet.freshness(updated, (NOW - 9 * DAY, None), NOW), "Updated 3 days ago")
        self.assertEqual(mod_sheet.freshness(updated, (NOW - 9 * DAY, True), NOW), "Up to date")   # same version
        self.assertEqual(mod_sheet.freshness(updated, (NOW, False), NOW), "Updated 3 days ago")    # receipt older
        self.assertEqual(mod_sheet.freshness(NOW - 3600, None, NOW), "Updated today")
        self.assertEqual(mod_sheet.freshness(NOW - DAY - 1, None, NOW), "Updated yesterday")
        self.assertEqual(mod_sheet.freshness(None, (NOW, True), NOW), "")

    def test_the_copy_on_this_pc_is_read_from_arks_mods_folder_and_the_receipt(self):
        folder = Path(tempfile.mkdtemp())
        (folder / f"{EXTINCTION}.mod").write_bytes(b"x")
        engine = SimpleNamespace(folder=folder, receipt=lambda mod_id: {"id": mod_id, "version": "77"})
        client = SimpleNamespace(_engine=lambda: engine, details={EXTINCTION: SimpleNamespace(version="77")})
        at, same = mod_sheet.installed_here(client, EXTINCTION)
        self.assertAlmostEqual(at, (folder / f"{EXTINCTION}.mod").stat().st_mtime)
        self.assertIs(same, True)
        client.details = {EXTINCTION: SimpleNamespace(version="78")}   # Steam has a newer one
        self.assertIs(mod_sheet.installed_here(client, EXTINCTION)[1], False)
        self.assertIsNone(mod_sheet.installed_here(None, EXTINCTION))

    def test_the_sheet_says_up_to_date_only_for_an_installed_mod(self):
        base = SheetBase("setUp")
        base.setUp()
        self.addCleanup(base.doCleanups)
        item = full_item(updated=int(NOW - 5 * DAY), requires=())
        folder = Path(tempfile.mkdtemp())
        (folder / f"{EXTINCTION}.mod").write_bytes(b"x")
        client = SimpleNamespace(_engine=lambda: SimpleNamespace(folder=folder), details={})
        installed = base.sheet(item, Lookup([item]), installed=lambda _id: True, client_mods=client)
        self.assertEqual(installed.fact_labels["Updated"][1], "Up to date")
        self.assertTrue(installed.installed_pill.isVisibleTo(installed))
        elsewhere = base.sheet(item, Lookup([item]), installed=lambda _id: False, client_mods=client)
        self.assertEqual(elsewhere.fact_labels["Updated"][1], "Updated 5 days ago")


class ModsPageBase(SheetBase):
    """The Mods page with the local fake of sharever.app, as tests/test_mods_page.py builds it."""

    def setUp(self):
        super().setUp()
        for target in (mods_list, mods_builder, mods_doctor, mods_page):
            patcher = mock.patch.object(target, "confirm", lambda *a, **k: True) if hasattr(target, "confirm") \
                else None
            if patcher is not None:
                patcher.start()
                self.addCleanup(patcher.stop)
        for target in (mods_builder, mods_doctor):
            patcher = mock.patch.object(target, "read_later", now)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(Dialog, "exec", lambda dialog: self.dialogs.append(dialog) or 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dialogs = []
        self.server = FakeModsServer()
        self.site = SimpleNamespace(calls=[], mods=[], revision=4)

        def world_call(path, body, callback, _words=""):
            self.site.calls.append((path, body))
            if path == "worlds/get":
                callback({"worldId": body["worldId"], "revision": self.site.revision, "mods": self.site.mods},
                         None, None)
            else:
                self.site.revision += 1
                self.site.mods = body["mods"]
                callback({"revision": self.site.revision}, None, None)
            return True

        features = SimpleNamespace(has=lambda name: name == "modlists")
        self.ctx = SimpleNamespace(social=SimpleNamespace(features=features,
                                                          client=SimpleNamespace(mods_post=self.server.post)),
                                   toast=lambda title, body="", *a, **k: self.toasts.append((title, body)))
        model = mods_page.ModsModel(self.ctx, worlds=lambda: [("w1", "Primal Sunday")], world_call=world_call)
        # For the whole test: Browse takes its pictures only when it opens, and then had the app's own (and Steam's).
        patcher = mock.patch("sharever_connect.mod_pictures.shared", return_value=self.pictures)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.view = mods_page.ModsView(self.ctx, model)
        self.view.search._workshop = ws.ServerWorkshop(self.server.route, Lookup())
        self.view.resize(1180, 820)
        self.view.show()
        self.addCleanup(self.view.deleteLater)
        self.api = mods_api.ModsApi(self.server.post)

    def saved_ids(self):
        return [[mod["id"] for mod in body["mods"]] for path, body in self.server.calls if path == "modlists/save"]


class NeedsComeAlong(ModsPageBase):
    def test_add_to_list_adds_the_mods_it_needs_and_says_so(self):
        self.view.show_tab("mine")
        self.view.add_mod(WorkshopItem(PRIMAL, "Primal Fear", requires=(ETERNAL,)))
        self.assertEqual(self.saved_ids()[-1], [ETERNAL, PRIMAL], "a needed mod loads above the mod")
        lookups = [body for path, body in self.server.calls if path == "mods/lookup"]
        self.assertEqual(lookups[-1]["ids"], [ETERNAL])
        made = self.server.lists[next(iter(self.server.lists))]
        self.assertEqual(made["mods"][0]["label"], "ARK Eternal")
        self.assertEqual(self.toasts[-1], ("Added Primal Fear and 1 mod it needs", "→ My mods"))

    def test_a_need_already_in_the_list_is_not_added_twice_and_goes_above_its_mod(self):
        made = self.api.save(name="Weekend", mods=[ModEntry("731604991", "S+"), ModEntry(PRIMAL, "Primal Fear")])
        self.view.show_tab("mine")
        self.view.add_mod(WorkshopItem("1609138312", "Dino Storage v2", requires=(PRIMAL,)))
        self.assertEqual([m["id"] for m in self.server.lists[made.id]["mods"]], ["731604991", PRIMAL, "1609138312"])
        self.assertEqual(self.toasts[-1], ("Added", "Dino Storage v2 → Weekend"))

    def test_the_sheet_adds_only_the_needs_kept_on(self):
        self.view.show_tab("mine")
        item = WorkshopItem(PRIMAL, "Primal Fear", requires=(ETERNAL,))
        sheet = self.view.open_mod(item)
        self.assertEqual(list(sheet.need_rows), [ETERNAL])
        self.assertIn("ARK Eternal", self.texts(sheet.need_rows[ETERNAL]))
        sheet.add_button.click()
        self.assertEqual(self.saved_ids()[-1], [ETERNAL, PRIMAL])
        self.assertEqual(self.toasts[-1][0], "Added Primal Fear and 1 mod it needs")
        self.assertIsNone(self.view.sheet, "the sheet closes as it adds")
        other = self.view.open_mod(WorkshopItem("731604991", "Structures Plus (S+)", requires=("1609138312",)))
        other.keep["1609138312"].setChecked(False)
        other.add_button.click()
        self.assertEqual(self.saved_ids()[-1], [ETERNAL, PRIMAL, "731604991"])
        self.assertEqual(self.toasts[-1][0], "Added")

    def test_add_to_world_brings_the_needed_mods_above_it(self):
        dialog = mods_browse.AddToWorld(None, self.view.model, WorkshopItem(PRIMAL, "Primal Fear",
                                                                            requires=(ETERNAL,)), self.view.toast)
        self.addCleanup(dialog.deleteLater)
        self.assertIn("with 1 mod it needs", dialog.what.text.text())
        dialog.accept()
        self.assertEqual([mod["id"] for mod in self.site.mods], [ETERNAL, PRIMAL])
        self.assertEqual(self.toasts[-1][0], "Added to world")
        self.assertTrue(self.toasts[-1][1].startswith("Primal Fear and 1 mod it needs → Primal Sunday"))

    def test_the_builder_saves_the_mods_its_picks_need(self):
        class Api:
            calls = []

            def _post_raw(self, path, body, limit):
                self.calls.append(body["ids"])
                return {"items": [{"id": ETERNAL, "found": True, "appMatches": True, "title": "ARK Eternal"}]}
        steam = SimpleNamespace(requires={PRIMAL: (ETERNAL,)})
        entries, added = mods_builder.with_needs(Api(), (ModEntry("731604991", "S+"), ModEntry(PRIMAL, "PF")),
                                                 steam, ["731604991", PRIMAL])
        self.assertEqual([entry.id for entry in entries], ["731604991", ETERNAL, PRIMAL])
        self.assertEqual((added, entries[1].label), (1, "ARK Eternal"))
        refused, none = mods_builder.with_needs(Api(), (ModEntry(PRIMAL, "PF"),), steam, [PRIMAL, ETERNAL])
        self.assertEqual((len(refused), none), (1, 0), "a pick Steam refused isn't asked about again")


class Closing(SheetBase):
    def test_esc_closes_the_sheet(self):
        sheet = self.sheet(WorkshopItem("3000000077", "Test mod"))
        closed = []
        sheet.closed.connect(lambda: closed.append(True))
        QApplication.sendEvent(sheet.close_button, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                                             Qt.KeyboardModifier.NoModifier))
        self.assertEqual(closed, [True])

    def test_the_mouse_back_button_and_close_close_it(self):
        sheet = self.sheet(WorkshopItem("3000000077", "Test mod"))
        closed = []
        sheet.closed.connect(lambda: closed.append(True))
        press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(10, 10), Qt.MouseButton.BackButton,
                            Qt.MouseButton.BackButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(sheet.panel, press)
        self.assertEqual(closed, [True])
        again = self.sheet(WorkshopItem("3000000077", "Test mod"))
        again.closed.connect(lambda: closed.append(True))
        again.close_button.click()
        self.assertEqual(closed, [True, True])

    def focus_host(self):
        """The host with the top bar's search first in its focus chain, as in the window, and a field of its own."""
        from PySide6.QtWidgets import QLineEdit

        from sharever_connect.overlays import TopSearch
        self.host.close()
        self.host = QWidget()
        column = QVBoxLayout(self.host)
        top = TopSearch()
        field = QLineEdit()
        column.addWidget(top)
        column.addWidget(field)
        self.host.resize(1100, 800)
        self.host.show()
        self.host.activateWindow()
        self.addCleanup(self.host.deleteLater)
        APP.processEvents()
        if self.host.focusWidget() is not None:   # the window opens with nothing in focus
            self.host.focusWidget().clearFocus()
        return top, field

    def test_closing_gives_the_focus_back_and_never_to_the_top_search(self):
        """22 Dec: closing the details put the keyboard focus into the top bar's Search (its "Ctrl+K" hint gone, a
        caret blinking). Focus goes back to what had it, or to nothing; never to the top search."""
        for slide in (False, True):
            with self.subTest(slide=slide):
                APP.setProperty("reduceMotion", not slide)
                top, field = self.focus_host()
                window = self.host.window()
                self.assertIsNone(window.focusWidget())
                sheet = self.sheet(WorkshopItem("3000000077", "Test mod"))
                APP.processEvents()
                sheet.close_sheet()
                if slide:
                    sheet.slide.stop()
                    sheet.finish()
                APP.processEvents()
                self.assertIsNot(window.focusWidget(), top, "never the top search")
                self.assertIsNone(window.focusWidget(), "nothing had it: nothing has it")
                field.setFocus()
                APP.processEvents()
                sheet = self.sheet(WorkshopItem("3000000077", "Test mod"))
                APP.processEvents()
                sheet.close_button.click()
                if slide:
                    sheet.slide.stop()
                    sheet.finish()
                APP.processEvents()
                self.assertIs(window.focusWidget(), field, "back to what had it")
        APP.setProperty("reduceMotion", True)

    def test_esc_in_a_dialog_over_the_sheet_is_the_dialogs(self):
        from PySide6.QtWidgets import QDialog
        sheet = self.sheet(WorkshopItem("3000000077", "Test mod"))
        dialog = QDialog(self.host)   # Add to which list?, opened from the sheet
        dialog.setModal(True)
        dialog.show()
        self.addCleanup(dialog.deleteLater)
        QApplication.sendEvent(dialog, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                                 Qt.KeyboardModifier.NoModifier))
        self.assertFalse(dialog.isVisible())
        self.assertFalse(sheet.closing, "the sheet stays")


class EntryPoints(ModsPageBase):
    def test_browse_card_details(self):
        self.view.search.show_page(ws.SearchPage("plus", (WorkshopItem("731604991", "Structures Plus (S+)"),), 1))
        self.view.search.cards[0].opened.emit(self.view.search.cards[0].item)
        self.assertIsInstance(self.view.sheet, mod_sheet.ModSheet)
        self.assertEqual(self.view.sheet.heading.text(), "Structures Plus (S+)")
        self.assertTrue(self.view.back_one(), "the mouse's back button closes the sheet first")
        self.assertIsNone(self.view.sheet)

    def test_a_list_row_details(self):
        self.api.save(name="Weekend", mods=[ModEntry(PRIMAL, "Primal Fear")])
        self.view.show_tab("mine")
        self.view.open_list(self.view.model.lists["mine"].lists[0])
        row = self.view.screen.rows[PRIMAL]
        self.assertEqual(row.details.text(), "Details")
        row.details.click()
        self.assertEqual(self.view.sheet.item.id, PRIMAL)
        self.assertEqual(self.view.sheet.heading.text(), "Primal Fear")

    def test_a_community_lists_mods(self):
        self.server.user = "bence"
        made = self.api.save(name="Primal pack", mods=[ModEntry(PRIMAL, "Primal Fear")])
        self.api.publish(made.id)
        self.server.user = "me"
        self.view.show_tab("community")
        from tests.test_ui import settle_reads
        settle_reads(APP, 2.0)
        self.view.community.cards[0].more.click()
        self.assertEqual(self.view.screen.back.text(), "Community")
        self.view.screen.rows[PRIMAL].details.click()
        self.assertEqual(self.view.sheet.item.id, PRIMAL)

    def test_a_builder_pick(self):
        pick = mods_api.Pick(PRIMAL, "Primal Fear", "Stronger dinos.", 1000, ())
        panel = mods_builder.BuilderPanel(self.view.model.api, details=self.view.open_mod)
        self.addCleanup(panel.deleteLater)
        row = mods_builder.PickRow(pick, False, True, lambda *a: None, True, lambda *a: None, panel.open_details)
        self.addCleanup(row.deleteLater)
        row.details.click()
        self.assertEqual((self.view.sheet.item.id, self.view.sheet.heading.text()), (PRIMAL, "Primal Fear"))

    def test_the_worlds_mods_tab(self):
        from sharever_connect.views.world_mods import WorldModsTab
        from tests.test_world_settings_tab import WORLD, FakeSocial
        social = FakeSocial({"worlds/get": ({"worldId": WORLD, "revision": 5, "role": "owner", "canEdit": True,
                                             "mods": [{"id": PRIMAL, "label": "Primal Fear", "enabled": True}]},
                                            None, None)})
        social.ctx = SimpleNamespace(window=SimpleNamespace(views=[QWidget(), self.view]))
        page = QScrollArea()
        tab = WorldModsTab(("web", {"worldId": WORLD}), social.call, lambda *a: None, lookup=lambda ids: {})
        holder = QWidget()
        QVBoxLayout(holder).addWidget(tab)
        page.setWidget(holder)
        page.resize(900, 700)
        page.show()
        self.addCleanup(page.deleteLater)
        row = tab.picker.row_of[PRIMAL]
        row.details.click()
        sheet = page.findChild(mod_sheet.ModSheet)
        self.assertIsNotNone(sheet, "the sheet covers the world's page")
        self.assertEqual(sheet.heading.text(), "Primal Fear")
        self.assertIsNotNone(sheet.actions.add_to_list, "the Mods page lends it Add to list")

    def test_check_with_mod_doctor_opens_the_doctor_on_the_mod_and_its_needs(self):
        sheet = self.view.open_mod(WorkshopItem(PRIMAL, "Primal Fear", requires=(ETERNAL,)))
        sheet.doctor_button.click()
        panel = self.view.ai.screen.panel
        self.assertIsInstance(panel, mods_doctor.DoctorPanel)
        self.assertEqual([entry.id for entry in panel.subject.mods], [ETERNAL, PRIMAL])
        checks = [body for path, body in self.server.calls if path == "mods/doctor"]
        self.assertEqual(checks[-1]["ai"], False, "the free rules check, never an AI call by itself")
        self.assertIsNotNone(mod_sheet.doctor_findings(PRIMAL), "the sheet remembers what it said")
        self.addCleanup(mod_sheet._doctor.clear)


# Pictures ----------------------------------------------------------------------------------------------------------
def pump(until, longest=5.0):
    end = time.monotonic() + longest
    while time.monotonic() < end:
        APP.processEvents()
        if until():
            return True
        time.sleep(0.002)
    return False


class SlowSteam:
    """Steam's image host with a realistic 150 ms a picture, counting how many download at once."""

    def __init__(self, delay=0.15):
        self.delay, self.data = delay, png(160, 160)
        self.lock = threading.Lock()
        self.now = self.most = self.count = 0

    def __call__(self, url):
        with self.lock:
            self.now += 1
            self.count += 1
            self.most = max(self.most, self.now)
        time.sleep(self.delay)
        with self.lock:
            self.now -= 1
        return self.data


def items(count, start=3_000_000_000):
    return [(str(start + n), f"https://images.steamusercontent.com/ugc/{n}/x/") for n in range(count)]


class FasterPictures(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.steam = SlowSteam()
        self.pictures = mod_pictures.Pictures(self.folder, fetch=self.steam, read_later=background.read_later)
        self.owner = QWidget()
        self.addCleanup(self.owner.deleteLater)

    def test_at_most_six_download_at_once(self):
        got = []
        began = time.perf_counter()
        self.pictures.want(self.owner, items(20), 56, 1.0, lambda mod_id, _pixmap: got.append(mod_id))
        self.assertTrue(pump(lambda: len(got) == 20))
        took = time.perf_counter() - began
        self.assertLessEqual(self.steam.most, mod_pictures.DOWNLOADS)
        self.assertEqual(mod_pictures.DOWNLOADS, 6)
        self.assertGreater(self.steam.most, 1, "pictures download side by side")
        self.assertLess(took, 20 * 0.15 * 0.6, "well under one at a time")

    def test_the_first_picture_comes_without_waiting_for_the_rest(self):
        got = []
        began = time.perf_counter()
        self.pictures.want(self.owner, items(12), 56, 1.0, lambda mod_id, _p: got.append(time.perf_counter()))
        self.assertTrue(pump(lambda: len(got) == 12))
        self.assertLess(got[0] - began, 0.6)
        self.assertLess(got[-1] - began, 1.2)

    def test_a_repeat_comes_from_memory_then_from_disk(self):
        got = []
        self.pictures.want(self.owner, items(4), 56, 1.0, lambda mod_id, _p: got.append(mod_id))
        self.assertTrue(pump(lambda: len(got) == 4))
        self.assertFalse(self.pictures.want(self.owner, items(4), 56, 1.0, lambda *_: self.fail("asked again")))
        self.assertTrue(all(self.pictures.cached(mod_id, 56, 1.0) is not None for mod_id, _url in items(4)))
        fetched = self.steam.count
        again = mod_pictures.Pictures(self.folder, fetch=self.steam, read_later=background.read_later)
        more = []
        again.want(self.owner, items(4), 56, 1.0, lambda mod_id, _p: more.append(mod_id))
        self.assertTrue(pump(lambda: len(more) == 4))
        self.assertEqual(self.steam.count, fetched, "the disk cache answered: no download")

    def test_a_page_fetched_ahead_shows_at_once(self):
        self.assertTrue(self.pictures.prefetch(items(3), 56, 1.0))
        self.assertTrue(pump(lambda: len(self.pictures.images) == 3))
        fetched = self.steam.count
        got = []
        self.pictures.want(self.owner, items(3), 56, 1.0, lambda mod_id, _p: got.append(mod_id))
        self.assertEqual(len(got), 3, "handed over at once, no read")
        self.assertEqual(self.steam.count, fetched)

    def test_a_card_asking_while_its_picture_is_fetched_ahead_waits_for_that_one(self):
        self.pictures.prefetch(items(1), 56, 1.0)
        pump(lambda: bool(self.pictures.ahead), 1.0)
        got = []
        self.pictures.want(self.owner, items(1), 56, 1.0, lambda mod_id, _p: got.append(mod_id))
        self.assertTrue(pump(lambda: got))
        self.assertEqual(self.steam.count, 1, "one download, not two")


class PictureFrames(unittest.TestCase):
    def test_pictures_arriving_and_fading_in_hold_no_frame_longer_than_8_ms(self):
        from sharever_connect.frame_watchdog import FrameWatchdog
        from PySide6.QtCore import QEventLoop, QTimer
        apply_theme(APP)
        server = FakeModsServer()
        folder = Path(tempfile.mkdtemp())
        pictures = mod_pictures.Pictures(folder, fetch=SlowSteam(), read_later=background.read_later)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        column = QVBoxLayout(page)
        results = wr.WorkshopResults(lambda _id: False, ws.ServerWorkshop(server.route, Lookup()), pictures,
                                     "Add to list", "Details", browse=True)
        column.addWidget(results)
        scroll.setWidget(page)
        scroll.resize(1000, 2000)
        self.addCleanup(scroll.deleteLater)
        scroll.show()
        # One page of Browse: 24 cards (the server's pages 1 and 2)
        self.assertTrue(pump(lambda: len(results.cards) == 24 and not results.queue and not results.loading))
        warm = wr.BrowseCard(WorkshopItem("3000000001", "Warm"))   # icons and pills drawn once
        warm.show_picture(mod_pictures.QPixmap(56, 56), fade=True)
        warm.deleteLater()
        import gc
        gc.collect()
        dog = FrameWatchdog(APP, lambda: True, sample=True)
        self.addCleanup(dog.close)
        loop = QEventLoop()
        began = time.perf_counter()
        poll = QTimer()
        poll.setInterval(5)

        def done():
            shown = all(card.picture.pixmap() is not None and not card.picture.pixmap().isNull()
                        and card.picture.alpha >= 1.0 for card in results.cards)
            return shown or time.perf_counter() - began > 5

        poll.timeout.connect(lambda: done() and loop.quit())
        poll.start()
        QTimer.singleShot(0, lambda: results.ask_visible(None))
        loop.exec()
        poll.stop()
        dog.close()
        self.assertTrue(all(card.picture.alpha >= 1.0 for card in results.cards), "every picture faded in")
        self.assertEqual(dog.stalls, [], f"a frame was held: {[(s.ms, s.what, s.where) for s in dog.stalls]}")

    def test_the_sheet_slides_in_without_holding_a_frame(self):
        from sharever_connect.frame_watchdog import FrameWatchdog
        from PySide6.QtCore import QEventLoop, QTimer
        apply_theme(APP)
        host = QWidget()
        host.resize(1100, 800)
        host.show()
        self.addCleanup(host.deleteLater)
        with mock.patch.object(mod_sheet, "motion_ms", lambda name: 230):
            sheet = mod_sheet.ModSheet(host, full_item(), mod_sheet.SheetActions(workshop=Lookup([full_item()])))
            pump(lambda: sheet.loaded, 3.0)
            warm = mod_sheet.ModSheet(host, full_item(), mod_sheet.SheetActions(workshop=Lookup()))
            warm.deleteLater()
            import gc
            gc.collect()
            dog = FrameWatchdog(APP, lambda: True, sample=True)
            self.addCleanup(dog.close)
            loop = QEventLoop()
            QTimer.singleShot(0, sheet.open)
            QTimer.singleShot(400, loop.quit)
            began = time.perf_counter()
            loop.exec()
            dog.close()
        self.assertLess(time.perf_counter() - began, 2)
        self.assertEqual(sheet.panel.x(), host.width() - sheet.panel.width(), "the sheet arrived")
        self.assertEqual(dog.stalls, [], f"a frame was held: {[(s.ms, s.what, s.where) for s in dog.stalls]}")
        sheet.close_sheet()

    def test_opening_and_closing_at_a_big_window_grab_the_page_once_and_fast(self):
        """22 Dec review: the slide grabbed the whole page on the UI thread as it opened and again as it closed, tens
        of ms at 4K. Now one small picture of the visible page just after it opens (none past PLAIN_FROM: a plain
        dim), used again as it closes; opening, taking that picture and closing each stay inside a frame (8 ms; the
        best of three tries, so a busy test PC's one slow moment doesn't decide)."""
        from PySide6.QtWidgets import QGridLayout, QPushButton

        from sharever_connect.components import label
        apply_theme(APP)
        for size in ((1100, 800), (2560, 1400), (3840, 2100)):
            with self.subTest(size=size):
                host = QWidget()
                grid = QGridLayout(host)
                for row in range(12):   # a page of words and buttons, as Browse's cards
                    for column in range(6):
                        grid.addWidget(label(f"Snap Builder Plus {row}.{column} - 977 KB - 1M subscribers", "small")
                                       if column % 2 else QPushButton(f"Add to list {row}"), row, column)
                host.resize(*size)
                host.show()
                self.addCleanup(host.deleteLater)
                pump(lambda: False, 0.05)
                timings, grabs, stills, catching = [], [], [], []
                real_grab = QWidget.grab
                with mock.patch.object(mod_sheet, "motion_ms", lambda name: 230), \
                        mock.patch.object(QWidget, "grab", lambda widget, *a: grabs.append(widget) or
                                          real_grab(widget, *a)):
                    for _ in range(4):   # the first warms Qt up and isn't counted
                        sheet = mod_sheet.ModSheet(host, full_item(),
                                                   mod_sheet.SheetActions(workshop=Lookup([full_item()])))
                        pump(lambda: sheet.loaded, 3.0)
                        grabs.clear()
                        began = time.perf_counter()
                        sheet.open()
                        opening = (time.perf_counter() - began) * 1000
                        self.assertIsNone(sheet.still, "the click that opens it doesn't wait for the picture")
                        began = time.perf_counter()
                        sheet.catch_still()   # the next event's work (its timer then finds it done)
                        catching.append((time.perf_counter() - began) * 1000)
                        sheet.slide.stop()
                        sheet.opened()
                        began = time.perf_counter()
                        sheet.close_sheet()
                        closing = (time.perf_counter() - began) * 1000
                        sheet.slide.stop()
                        sheet.finish()
                        timings.append((opening, closing))
                        stills.append(sheet.still)
                        self.assertLessEqual(len(grabs), 1, "the page is grabbed at most once, as the sheet opens")
                still = stills[-1]
                if size[0] * size[1] > mod_sheet.PLAIN_FROM:
                    self.assertIsNone(still, "a 1440p or 4K page slides over a plain dim")
                else:
                    self.assertIsNotNone(still)
                    self.assertLessEqual(still.width() * still.height(), mod_sheet.STILL_PIXELS * 1.01)
                opening = min(first for first, _ in timings[1:])
                closing = min(second for _, second in timings[1:])
                caught = min(catching[1:])
                self.assertLess(opening, 8, f"opening took {opening:.1f} ms")
                self.assertLess(caught, 8, f"the picture took {caught:.1f} ms")
                self.assertLess(closing, 8, f"closing took {closing:.1f} ms")


if __name__ == "__main__":
    unittest.main()
