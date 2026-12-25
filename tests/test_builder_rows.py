"""The Modpack Builder's rows open (24 Dec, the owner: the details of a mod as windows that open). Closed, a row shows
its picture, name, size, its reason on one line, how many notes are inside, and whatever is a real warning; a click
anywhere on it opens its notes and sources, its own buttons don't. Made-up packs only; nothing is called."""

import re
import unittest
from unittest import mock

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea

from sharever_connect import mods_ai, mods_api
from sharever_connect.components import AccordionRow, stable_gutter
from sharever_connect.mods_api import Claim, Pack, PackWarning, Pick, Research, Source
from sharever_connect.pages import page
from sharever_connect.views import mods_builder
from tests import layout_fit
from tests.test_mods_builder import APP, WORKSHOP, BuilderTestCase
from tests.test_plain_text import offenders

LONG_NAME = "An Extremely Long Mod Name That Its Maker Never Shortened: Castles, Keeps & Keepers Remastered Ultimate"
LONG_REASON = "Easy building with snap points, pipes and machines, asked for in the brief, and light on the server. " * 3
MARKUP = "<b>bold</b> <img src=\"http://evil.example/p.png\">"
# 1920x1080 and the smallest window (800x600) as the app gives them, at 100 % and at 150 % scale: the widths left
# beside the sidebar.
SIZES = ((1680, 960), (1100, 620), (720, 520))


def sources(mod_id, count, quote="Adds snap points."):
    urls = (WORKSHOP + mod_id, f"https://ark.wiki.gg/wiki/Mod:{mod_id}",
            f"https://steamcommunity.com/workshop/filedetails/discussion/{mod_id}/")
    return tuple(Source("Page", url, 1, quote) for url in urls[:count])


def mod(index):
    return str(700_000_000 + index)


def pack_of(count, long=False, notes=lambda index: index % 4):
    picks = [Pick(mod(index), LONG_NAME if long else f"Mod {index}", LONG_REASON if long and index % 2 else "Asked for",
                  None if index % 5 == 4 else (index + 1) * 1024 ** 2, sources(mod(index), notes(index)))
             for index in range(count)]
    core = max(1, count * 2 // 3)
    return Pack("A pack", tuple(picks[:core]), tuple(picks[core:]))


def warning(kind, *mods):
    return PackWarning(kind, "Two mods clash", "Both change the same items. Use one of them.", tuple(mods))


class RowsCase(BuilderTestCase):
    def panel(self, pack=None, warnings=(), **extra):
        panel = mods_builder.BuilderPanel(self.api, allowance=self.allowance, details=extra.pop("details", None), **extra)
        self.addCleanup(panel.deleteLater)
        panel.brief.hide()
        panel.work.show()
        if pack is not None:
            panel.show_pack(pack)
            panel.show_warnings(warnings)
            panel.redraw()
        return panel

    def shown(self, panel, size=(1280, 800)):
        screen, layout = page(roomy=True)
        layout.addWidget(panel)
        layout.addStretch()
        area = QScrollArea()
        area.setWindowTitle("Builder")   # a window without a title is kept off the screen (StrayWindowGuard)
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(screen)
        stable_gutter(area)   # as the window's pages
        area.resize(*size)
        area.show()
        self.addCleanup(area.deleteLater)
        self.settle()
        return area

    @staticmethod
    def settle():
        for _ in range(6):
            APP.processEvents()

    @staticmethod
    def rows(panel):
        return [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)]

    def click(self, widget, at=None):
        """A real press and release at ``at`` of ``widget``, sent to whatever is there, as the window does."""
        window = widget.window()
        point = widget.mapTo(window, at if at is not None else widget.rect().center())
        target = window.childAt(point) or window
        local = QPointF(target.mapFrom(window, point))
        for kind, buttons in ((QMouseEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                              (QMouseEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
            QApplication.sendEvent(target, QMouseEvent(kind, local, QPointF(window.mapToGlobal(point)),
                                                       Qt.MouseButton.LeftButton, buttons,
                                                       Qt.KeyboardModifier.NoModifier))


class ClosedRows(RowsCase):
    def test_a_closed_row_says_how_many_notes_are_inside(self):
        panel = self.panel(pack_of(4))
        rows = self.rows(panel)
        self.assertTrue(all(isinstance(row, AccordionRow) for row in rows), "the app's own row that opens")
        self.assertEqual([row.count_label.text() for row in rows], ["", "1 note", "2 notes", "3 notes"])
        self.assertTrue(all(row.body.isHidden() and not row.filled for row in rows), "closed, and nothing made yet")
        self.assertEqual([row.chevron.isHidden() for row in rows], [True, False, False, False])
        self.assertTrue(rows[0].count_label.isHidden(), "nothing inside: no arrow and no count")

    def test_a_row_with_nothing_inside_takes_no_click(self):
        panel = self.panel(pack_of(1))
        self.shown(panel)
        row, = self.rows(panel)
        self.click(row.title)
        self.assertFalse(row.expanded)
        self.assertEqual(row.header.cursor().shape(), Qt.CursorShape.ArrowCursor)

    def test_a_real_warning_is_on_the_closed_row_in_words_with_an_icon(self):
        warnings = (warning("compatibility", mod(0), mod(1)), warning("outdated", mod(0)),
                    warning("compatibility", mod(0)), warning("performance", mod(2)))
        panel = self.panel(pack_of(4), warnings)
        self.shown(panel)
        first, second, tip, plain = self.rows(panel)
        self.assertEqual([chip.words for chip in first.alert_chips], ["Compatibility", "Outdated"], "each kind once")
        self.assertEqual([chip.words for chip in second.alert_chips], ["Compatibility"])
        for chip in first.alert_chips:
            self.assertTrue(chip.isVisibleTo(panel))
            self.assertEqual(chip.property("tone"), "warning")
            self.assertFalse(chip.findChild(QLabel).pixmap().isNull())
        self.assertEqual(tip.alert_chips, [], "a tip is no warning: a note inside")
        self.assertEqual((first.notes, tip.notes, plain.notes), (3, 3, 3))
        self.assertIn("Compatibility", first.header.accessibleName())
        first.header.clicked.emit()
        texts = [label.text() for label in first.body.findChildren(QLabel)]
        self.assertEqual(texts.count("Both change the same items. Use one of them."), 3, "what it is about, inside")

    def test_an_open_row_wears_the_badge_of_its_one_warning_once(self):
        warnings = (warning("compatibility", mod(0), mod(1)), warning("outdated", mod(0)), warning("performance", mod(2)))
        panel = self.panel(pack_of(4), warnings)
        self.shown(panel)
        two, one, tip, _plain = self.rows(panel)
        for row in (two, one, tip):
            row.set_expanded(True, animate=False)
        self.settle()
        shown = [[note.chip.isVisibleTo(panel) for note in row.warning_notes] for row in (two, one, tip)]
        self.assertEqual(shown[1], [False], "its head says Compatibility already")
        self.assertEqual(shown[0], [True, True], "two warnings: which text belongs to which")
        self.assertEqual(shown[2], [True], "a tip isn't in the head")
        self.assertEqual([chip.words for chip in one.alert_chips], ["Compatibility"], "and it stays there while open")

    def test_a_mod_steam_does_not_have_says_so_on_its_closed_row(self):
        self.server.steam_gone.add(mod(1))
        made = []
        panel = self.panel(pack_of(3), create=lambda name, entries: made.append(entries))
        with mock.patch.object(mods_ai, "check_on_steam",
                               lambda api, ids: mods_ai.SteamCheck({i: i for i in ids if i != mod(1)})):
            panel.create_button.click()
        rows = self.rows(panel)
        self.assertEqual([[chip.words for chip in row.alert_chips] for row in rows], [[], ["No longer on Steam"], []])
        with mock.patch.object(mods_ai, "check_on_steam", lambda api, ids: mods_ai.SteamCheck({}, False)):
            panel.create_button.click()
        self.assertEqual([len(row.alert_chips) for row in rows], [0, 1, 0], "Steam didn't answer: nothing new is known")
        with mock.patch.object(mods_ai, "check_on_steam", lambda api, ids: mods_ai.SteamCheck({i: i for i in ids})):
            panel.create_button.click()
        self.assertEqual([len(row.alert_chips) for row in rows], [0, 0, 0], "it is there again")

    def test_server_text_is_plain_text(self):
        pick = Pick(mod(1), MARKUP, MARKUP, 5, sources(mod(1), 2, MARKUP))
        panel = self.panel(Pack("P", (pick,), ()), (PackWarning("server", MARKUP, MARKUP, (mod(1),)),))
        row, = self.rows(panel)
        row.show_research(Research("mod", (Claim(MARKUP, sources(mod(1), 1, MARKUP)),), False, "x", False, 5))
        row.set_expanded(True, animate=False)
        self.assertEqual(offenders(panel), [])


class Opening(RowsCase):
    def test_a_click_anywhere_on_the_row_opens_it_and_another_closes_it(self):
        panel = self.panel(pack_of(4))
        self.shown(panel)
        row = self.rows(panel)[3]
        for part in (row.title, row.tile, row.reason, row.size_label, row.count_label, row.chevron):
            self.click(part)
            self.assertTrue(row.expanded, type(part).__name__)
            row.motion.finish()
            self.assertTrue(row.sources.isVisibleTo(panel))
            self.click(part)
            self.assertFalse(row.expanded)
            row.motion.finish()

    def test_its_own_buttons_never_open_or_close_it(self):
        opened, looked = [], []
        panel = self.panel(pack_of(12), details=opened.append)
        self.shown(panel, (1280, 2600))
        row = self.rows(panel)[9]          # an optional one with a source
        self.click(row.details)
        self.click(row.switch)
        self.assertEqual((len(opened), row.switch.isChecked(), row.expanded), (1, True, False))
        bare = self.rows(panel)[8]         # one with no sources: Look up
        bare.look_up.clicked.connect(lambda: looked.append(1))
        with mock.patch.object(panel, "api", None):
            self.click(bare.look_up)
        bare.set_status(mods_builder.LOOKUP_FAILED, failed=True)
        self.settle()
        with mock.patch.object(panel, "api", None):
            self.click(bare.retry)
        self.assertEqual((looked, bare.expanded), ([1], False))
        row.set_expanded(True, animate=False)
        self.settle()
        self.click(row.details)
        self.click(row.switch)
        self.assertTrue(row.expanded, "and open it stays open")

    def test_two_stay_open_and_the_clicked_row_stays_where_it_is(self):
        panel = self.panel(pack_of(16))
        area = self.shown(panel)
        rows = self.rows(panel)
        bar = area.verticalScrollBar()
        bar.setValue(300)
        self.settle()
        for row in (rows[5], rows[6], rows[3]):
            before = row.mapTo(area, QPoint(0, 0)).y()
            chat = panel.chat.mapTo(area, QPoint(0, 0)).y()
            self.click(row.title)
            seen = set()
            motion = row.motion
            self.assertTrue(motion.running)
            self.assertIsNone(row._shot, "it folds live: the pictures would move the chat beside it")
            for step in range(1, 11):
                motion._step(step / 10)
                seen.add((row.mapTo(area, QPoint(0, 0)).y(), panel.chat.mapTo(area, QPoint(0, 0)).y()))
            motion.finish()
            seen.add((row.mapTo(area, QPoint(0, 0)).y(), panel.chat.mapTo(area, QPoint(0, 0)).y()))
            self.assertEqual(seen, {(before, chat)})
            self.assertEqual(bar.value(), 300)
        self.assertTrue(rows[3].expanded and rows[5].expanded and rows[6].expanded, "opening one closes no other")

    def test_the_inside_is_made_at_the_first_opening_only(self):
        panel = self.panel(pack_of(40))
        rows = self.rows(panel)
        self.assertFalse(any(row.filled for row in rows))
        rows[3].set_expanded(True, animate=False)
        first = rows[3].sources
        self.assertEqual([row.filled for row in rows].count(True), 1)
        rows[3].set_expanded(False, animate=False)
        rows[3].set_expanded(True, animate=False)
        self.assertIs(rows[3].sources, first)


class StayingOpen(RowsCase):
    def test_open_rows_stay_open_while_the_same_results_are_painted_again(self):
        panel = self.panel(pack_of(4))
        rows = self.rows(panel)
        rows[2].set_expanded(True, animate=False)
        rows[3].set_expanded(True, animate=False)
        panel.show_pack(panel.pack)
        panel.show_warnings(())
        self.assertEqual([row.expanded for row in self.rows(panel)], [False, False, True, True])
        self.assertTrue(self.rows(panel)[3].filled)
        bigger = pack_of(6)
        panel.show_pack(bigger)      # mods added
        self.assertEqual([row.pick.id for row in self.rows(panel) if row.expanded], [mod(2), mod(3)])

    def test_facts_that_arrive_go_into_an_open_row_without_closing_it(self):
        panel = self.panel(pack_of(4))
        self.shown(panel)
        row = self.rows(panel)[2]
        row.set_expanded(True, animate=False)
        row.show_research(Research("mod", (Claim("It needs a restart.", sources(mod(2), 1)),), False, "x", False, 5))
        self.assertTrue(row.expanded)
        self.assertEqual((row.claims.count(), row.count_label.text()), (2, "3 notes"))
        panel.show_warnings((warning("server", mod(2)),))
        self.assertTrue(row.expanded)
        self.assertEqual((len(row.warning_notes), row.count_label.text()), (1, "4 notes"))
        self.assertIsNotNone(row.sources)

    def test_a_long_reason_alone_keeps_its_row_open_over_a_repaint(self):
        pack = Pack("P", (Pick(mod(0), "One", LONG_REASON, 5, ()), Pick(mod(1), "Two", "Asked for", 5, ())), ())
        panel = self.panel(pack)
        self.shown(panel)
        row = self.rows(panel)[0]
        self.assertTrue(row.reason_cut)
        row.set_expanded(True, animate=False)
        panel.show_pack(pack)
        self.settle()
        self.assertTrue(self.rows(panel)[0].expanded)
        self.assertEqual(self.rows(panel)[0].whole.text(), " ".join(LONG_REASON.split()))

    def test_a_new_result_starts_closed(self):
        panel = self.panel(pack_of(4))
        for row in self.rows(panel):
            row.set_expanded(True, animate=False)
        other = pack_of(5)
        panel.show_pack(Pack("Another", other.core[1:], other.optional))   # one is gone: another pack
        self.assertFalse(any(row.expanded for row in self.rows(panel)))
        self.rows(panel)[1].set_expanded(True, animate=False)
        panel.start_over()
        panel.show_pack(pack_of(5))
        self.assertFalse(any(row.expanded for row in self.rows(panel)), "after Start over too")


class Fitting(RowsCase):
    def test_nothing_is_cut_or_overlaps_with_1_16_and_40_mods(self):
        for count in (1, 16, 40):
            for size in SIZES:
                with self.subTest(count=count, size=size):
                    panel = self.panel(pack_of(count, long=True), (warning("compatibility", mod(0), mod(1)),),
                                       details=lambda item: None)
                    panel.note_steam([mod(0)], [mod(0)])
                    panel.lookups.put_off = {mod(0), mod(count - 1)}
                    for mod_id in panel.lookups.put_off:
                        panel.show_row_state(mod_id)   # "Waiting its turn…" on the closed row
                    panel.show_side("pack")   # in the small window one at a time
                    area = self.shown(panel, size)
                    self.assertEqual(layout_fit.problems(panel.pack_card), [], "closed")
                    rows = self.rows(panel)
                    for row in (rows[0], rows[-1]):
                        row.set_expanded(True, animate=False)
                    self.settle()
                    self.assertEqual(layout_fit.problems(panel.pack_card), [], "open")
                    tops = [(row.mapTo(panel, QPoint(0, 0)).y(), row.height()) for row in rows]
                    for (top, height), (below, _) in zip(tops, tops[1:]):
                        self.assertLessEqual(top + height, below, "no row over another")
                    for row in rows:
                        self.assertLessEqual(row.title.geometry().right(), row.size_label.geometry().left())
                    area.hide()

    def test_the_words_are_short_and_plain(self):
        self.assertIsNone(re.search(r"\b(we|us|our|I|me)\b", mods_builder.NO_LONGER_ON_STEAM[0], re.I))


if __name__ == "__main__":
    unittest.main()
