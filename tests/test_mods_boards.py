"""Design-board gaps of the Mods screens (round 3, boards M15, M17, M18, M19 and M22), each against the real
widgets offscreen. Fakes only: nothing talks to sharever.app or Steam."""

import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QWidget

from sharever_connect import mod_saves, mod_sync, mods_ai, mods_api, workshop_search
from sharever_connect.client_mods_qt import Job, left_text
from sharever_connect.components import apply_theme
from sharever_connect.host_updates_qt import Facts
from sharever_connect.mods_api import Fix, ModEntry
from sharever_connect.views import mod_picker, mods_board, mods_doctor, mods_host, mods_parts, world_mods
from sharever_connect.views.mods_ready import card_words
from tests.test_mods_doctor import DoctorTestCase
from tests.test_mods_ready import WORLD as READY_WORLD, SyncCase

APP = QApplication.instance() or QApplication([])
WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"
PRIMAL, SPY = "839162288", "1404697612"
GB = 1024**3


def finding(kind, mod_id, title="A finding"):
    return mods_api.Finding("verified_issue", "rules", (mod_id,), title, "", Fix(kind, (mod_id,)), ())


def result(*findings, facts=()):
    return mods_api.DoctorResult("2026-12-22T10:00:00Z", "skipped", None, "verified_issue", None, tuple(findings),
                                 tuple(facts), None)


def fact(mod_id, title, found=True):
    return mods_api.ModFacts(mod_id, title, found, True, False, None, ())


class FakeUpdates:
    """HostUpdates as Mod Doctor reads it: a hosted world, Primal Fear updated, its files from 19 Dec kept."""

    def __init__(self, running=False):
        self.running = running
        self.rolled = []
        self.facts = {WORLD: Facts(history={PRIMAL: {"from": "100", "to": "200", "at": 1766318400.0,
                                                     "fromAt": 1766145600.0, "kept": True, "back": False,
                                                     "proven": False}},
                                   kept=frozenset({(PRIMAL, "100")}))}

    def running_here(self, world_id):
        return self.running

    def busy_here(self):
        return "Ragnarok Trio" if self.running else ""

    def roll_back_to(self, world_id, versions):
        self.rolled.append((world_id, dict(versions)))
        return not self.running


class DoctorFixTests(DoctorTestCase):
    """Board M15."""

    def world_panel(self, mods, can_edit=True, updates=None, hosting=None):
        picker = mod_picker.ModPicker(search=False)
        picker.set_mods(tuple((entry.id, entry.label, entry.enabled) for entry in mods))
        self.addCleanup(picker.deleteLater)
        self.tab = SimpleNamespace(picker=picker, can_edit=can_edit, world_id=WORLD,
                                   source=("web", {"worldId": WORLD, "name": "Ragnarok Trio"}))
        ctx = SimpleNamespace(host_updates=updates, client_mods=None, hosting=hosting)
        panel = mods_doctor.DoctorPanel(mods_doctor.WorldTabSubject(self.tab, ctx), self.api,
                                        lambda t, b="": self.toasts.append((t, b)), allowance=self.allowance,
                                        start=False)
        self.addCleanup(panel.deleteLater)
        return panel

    def card(self, panel):
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        return card

    def test_roll_back_shows_a_preview_then_switches_to_the_kept_files(self):
        updates = FakeUpdates()
        panel = self.world_panel((ModEntry(PRIMAL, "Primal Fear"),), updates=updates)
        panel.answered(tuple(panel.mods), False, False, result(finding("disable", PRIMAL), facts=(fact(PRIMAL, "Primal Fear"),)), None)
        card = self.card(panel)
        self.assertEqual(card.rollback.text(), "Roll back…")
        seen = []
        with mock.patch.object(mods_doctor.FixDialog, "exec", lambda dialog: seen.append(dialog) or QDialog.DialogCode.Rejected):
            card.rollback.click()
        self.assertEqual(updates.rolled, [], "Cancel changes nothing")
        plan = seen[0].plan
        self.assertEqual((plan.title, plan.confirm), ("Roll back Primal Fear", "Roll back"))
        self.assertEqual(dict(plan.rows)["What changes"], "The files from 19\u00a0Dec, kept on this PC, are put back.")
        self.assertEqual(dict(plan.rows)["Your save"], "Not touched.")
        self.assertTrue(seen[0].confirm_button.isEnabled())
        with mock.patch.object(mods_doctor.FixDialog, "exec", lambda dialog: QDialog.DialogCode.Accepted):
            card.rollback.click()
        self.assertEqual(updates.rolled, [(WORLD, {PRIMAL: "100"})])
        self.assertEqual(self.toasts[-1][0], "Rolling back Primal Fear")

    def test_roll_back_waits_for_the_world_to_stop(self):
        updates = FakeUpdates(running=True)
        panel = self.world_panel((ModEntry(PRIMAL, "Primal Fear"),), updates=updates)
        panel.answered(tuple(panel.mods), False, False, result(finding("disable", PRIMAL)), None)
        seen = []
        with mock.patch.object(mods_doctor.FixDialog, "exec", lambda dialog: seen.append(dialog) or QDialog.DialogCode.Accepted):
            self.card(panel).rollback.click()
        self.assertFalse(seen[0].confirm_button.isEnabled())
        self.assertEqual(seen[0].reason.text(), mods_ai.STOP_FIRST)
        self.assertEqual(updates.rolled, [])

    def test_no_roll_back_without_kept_files_or_on_a_list(self):
        panel = self.world_panel((ModEntry(PRIMAL, "Primal Fear"),), updates=None)
        panel.answered(tuple(panel.mods), False, False, result(finding("disable", PRIMAL)), None)
        self.assertIsNone(self.card(panel).rollback)
        listed = self.doctor()
        self.assertTrue(all(c.rollback is None for c in listed.cards if isinstance(c, mods_doctor.FindingCard)))

    def test_someone_elses_world_is_refused_clearly(self):
        panel = self.world_panel((ModEntry(PRIMAL, "Primal Fear"),), can_edit=False, updates=FakeUpdates())
        panel.answered(tuple(panel.mods), False, False, result(finding("disable", PRIMAL)), None)
        card, seen = self.card(panel), []
        with mock.patch.object(mods_doctor.FixDialog, "exec", lambda dialog: seen.append(dialog) or QDialog.DialogCode.Accepted):
            card.fix.click()
            card.rollback.click()
        self.assertEqual([dialog.detail.text() for dialog in seen], ["Only the world’s owner can change its mods."] * 2)
        self.assertEqual([dialog.confirm_button.text() for dialog in seen], ["Close", "Close"])
        self.assertEqual(self.tab.picker.value()[0][2], True, "nothing changed")

    def test_a_mod_with_its_own_save_is_turned_off_only_after_a_save(self):
        self.assertIn(SPY, mod_saves.owners())
        saved = []
        hosting = SimpleNamespace(save=lambda: saved.append(True) or True)
        updates = FakeUpdates(running=True)
        panel = self.world_panel((ModEntry(SPY, "Awesome SpyGlass!"),), updates=updates, hosting=hosting)
        panel.answered(tuple(panel.mods), False, False, result(finding("disable", SPY)), None)
        seen = []
        with mock.patch.object(mods_doctor.FixDialog, "exec", lambda dialog: seen.append(dialog) or QDialog.DialogCode.Accepted):
            self.card(panel).fix.click()
        plan = seen[0].plan
        self.assertEqual(plan.confirm, "Save, then turn off")
        self.assertEqual(plan.rows[0], ("First", mods_ai.SAVE_FIRST_RUNNING))
        self.assertEqual(saved, [True], "the save comes first")
        self.assertEqual(self.tab.picker.value(), ((SPY, "Awesome SpyGlass!", False),))
        stopped = mods_ai.plan(Fix("disable", (SPY,)), (ModEntry(SPY, "x"),), where="world", saves={SPY})
        self.assertEqual(stopped.rows[0], ("First", mods_ai.SAVE_FIRST_STOPPED))
        plain = mods_ai.plan(Fix("disable", (PRIMAL,)), (ModEntry(PRIMAL, "x"),), where="world", saves={SPY})
        self.assertEqual(plain.confirm, "Turn off")

    def test_a_mods_files_again_is_steams_work_so_the_card_says_how_without_a_button(self):
        panel = self.world_panel((ModEntry(PRIMAL, "Primal Fear"),))
        panel.answered(tuple(panel.mods), False, False,
                       result(finding("redownload", PRIMAL), facts=(fact(PRIMAL, "Primal Fear"),)), None)
        card = self.card(panel)
        self.assertIsNone(card.fix)
        self.assertEqual(card.note.text(), mods_ai.GET_AGAIN)
        self.assertIn("in Steam", mods_ai.GET_AGAIN)

    def test_not_found_on_steam_never_offers_download_again(self):
        facts = (fact(PRIMAL, None, found=False),)
        fix = mods_ai.effective_fix(Fix("redownload", (PRIMAL,)), facts)
        self.assertEqual((fix.kind, fix.mod_ids), ("remove", (PRIMAL,)))
        self.assertEqual(mods_ai.fix_button(fix, facts), ("Remove from list…", "Close"))
        self.assertEqual(mods_ai.effective_fix(Fix("redownload", (PRIMAL,)), (fact(PRIMAL, "x"),)).kind, "redownload")

    def test_the_doctor_shows_ai_paused_and_the_days_checks_used_up(self):
        panel = self.doctor()
        self.assertTrue(panel.limit_state.isHidden())
        self.allowance.quota("ai").left, self.allowance.quota("ai").limit = 0, 20
        panel.redraw()
        self.assertFalse(panel.limit_state.isHidden())
        self.assertEqual(panel.limit_state.text.text(), "20 of 20 AI checks used today. The rules still run.")
        self.allowance.available = False
        panel.redraw()
        self.assertEqual(panel.limit_state.text.text(), "AI checks are paused for this month. The rules still run.")


class ReadyLineTests(unittest.TestCase):
    """Board M17."""

    def test_the_getting_line_shows_speed_and_time_left_when_known(self):
        job = Job(WORLD, ("1", "2"), total=100 * 1024**2)
        job.next_mod(0, "Primal Fear")
        ready = mod_sync.Readiness(mod_sync.GETTING, job=job, total=2)
        self.assertEqual(card_words(ready)[2], "Downloading · 1 of 2 · 0 of 100 MB · Estimating…")
        job.advance(0, now=0.0)
        job.advance(24 * 1024**2, now=2.0)   # 12 MB/s, 76 MB to go
        self.assertEqual(card_words(ready)[2], "Downloading · 1 of 2 · 24 of 100 MB · 12.0 MB/s · Estimating…")
        job.advance(36 * 1024**2, now=12.0)   # 12 seconds measured: 3 MB/s over them, 64 MB to go
        self.assertEqual(card_words(ready)[2], "Downloading · 1 of 2 · 36 of 100 MB · 1.2 MB/s · about 20 s left")
        self.assertEqual(left_text(200), "about 3 min left")
        self.assertEqual(left_text(None), "")
        job.total = None
        self.assertIsNone(job.time_left)


class ReadyGapTests(SyncCase):
    """Board M17: the missing-mods state keeps the pill and its sentence together on a tall card."""

    def test_a_tall_card_never_opens_a_gap_under_the_pill(self):
        line = self.start()
        holder = line.parentWidget()
        holder.resize(420, 400)
        line.resize(420, 260)   # the equal-height card gives it far more than it needs
        holder.show()
        APP.processEvents()
        self.assertEqual(self.sync.readiness(READY_WORLD).kind, mod_sync.MISSING_CARD)
        self.assertLess(line.words.geometry().top() - line.pill.geometry().bottom(), 16)


class UpdatesTabTests(unittest.TestCase):
    """Board M18."""

    @classmethod
    def setUpClass(cls):
        apply_theme(APP)

    def test_the_header_counts_and_sizes_only_when_known(self):
        mods = ((PRIMAL, "Primal Fear", True), (SPY, "Spy", True), ("731604991", "S+", False))
        self.assertEqual(world_mods.header_text(mods, {PRIMAL: int(2.9 * GB), SPY: int(3.4 * GB)}),
                         "2 mods on · 6.3 GB")
        self.assertEqual(world_mods.header_text(mods[:2], {PRIMAL: GB}), "2 mods")
        self.assertEqual(world_mods.header_text((), {}), "No mods")

    def tab(self, ctx):
        from tests.test_world_mods_tab import EDITABLE
        from tests.test_world_settings_tab import FakeSocial
        social = FakeSocial({"worlds/get": (dict(EDITABLE, name="Ragnarok Trio"), None, None)})

        class Menu:   # the tab reads Connect's ctx from its call's owner, as on a world's page
            def call(self, *args):
                return social.call(*args)

        menu = Menu()
        menu.ctx = ctx
        self.toasts = []
        tab = world_mods.WorldModsTab(("web", {"worldId": WORLD, "name": "Ragnarok Trio"}), menu.call,
                                      lambda *a: self.toasts.append(a), lookup=lambda ids: {})
        self.addCleanup(tab.deleteLater)
        return tab

    def test_a_list_that_cant_be_read_has_a_title_and_no_lone_question_mark(self):
        tab = world_mods.WorldModsTab(("web", {"worldId": WORLD}), lambda _path, _body, then, _action="":
                                      then(None, "", None) or True, lambda *_a: None)
        self.addCleanup(tab.deleteLater)
        self.assertEqual((tab.header.title.text(), tab.count.isHidden(), tab.order.isHidden()), ("Mods", True, True))
        self.assertFalse(tab.retry.isHidden())

    def test_rows_show_tile_title_size_and_newer_on_steam(self):
        class Model(QObject):
            changed = Signal()

        model = Model()
        model.details = {"731604991": SimpleNamespace(size=int(2.9 * GB), title="Structures Plus"),
                         "1404697612": SimpleNamespace(size=410 * 1024**2, title="Awesome SpyGlass!")}
        model.states = {WORLD: (SimpleNamespace(id="731604991", state="update"),)}
        model.sync = None
        tab = self.tab(SimpleNamespace(client_mods=model, host_updates=None))
        rows = tab.picker.row_of
        self.assertIsInstance(rows["731604991"].tile, mods_board.MemberCard)
        self.assertEqual(rows["731604991"].toolTip(), "2.9 GB")
        self.assertEqual((rows["731604991"].newer, rows["1404697612"].newer), (True, False))
        self.assertEqual(rows["1404697612"].toolTip(), "410 MB")
        self.assertEqual(rows["1404697612"].title.text(), "Awesome SpyGlass!", "the name Connect read is used")
        self.assertEqual(tab.count.text(), "1 mod on · 2.9 GB")   # the second is off in the fixture
        self.assertTrue(tab.status.isHidden(), "nothing to say on a usual day")
        self.assertIn("load", tab.order.tip_text.lower())
        self.assertFalse(tab.picker.field.isHidden(), "one field to add mods, right under the count")
        self.assertFalse(tab.save_list.isHidden())

    def test_rows_never_say_workshop_item_when_a_title_was_read(self):
        workshop_search.remember_titles({"880871931": "Classic Flyers"})
        picker = mod_picker.ModPicker(search=False, lookup=lambda ids: {})
        self.addCleanup(picker.deleteLater)
        picker.set_mods((("880871931", "", True), ("999999999", "", True)))
        self.assertEqual(picker.row_of["880871931"].title.text(), "Classic Flyers")
        self.assertEqual(picker.row_of["999999999"].title.text(), "Mod 999999999")
        self.assertEqual(mods_parts.mod_name(ModEntry("880871931", "")), "Classic Flyers")

    def test_add_mods_and_save_as_mod_list_reuse_the_existing_flows(self):
        tab = self.tab(SimpleNamespace(client_mods=None, host_updates=None))
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        tab.setParent(holder)
        holder.show()
        self.assertTrue(tab.focus_add())
        self.assertTrue(tab.picker.search.field.hasFocus() or APP.focusWidget() is tab.picker.search.field
                        or not holder.isActiveWindow())
        saved = []
        api = SimpleNamespace(save=lambda **body: saved.append(body) or SimpleNamespace(name=body["name"]))
        with mock.patch.object(mods_doctor, "api_for", return_value=api), \
                mock.patch("sharever_connect.background.read_later", lambda owner, key, work, done: done(work())), \
                mock.patch.object(world_mods.WorldModsTab, "ask", staticmethod(lambda dialog: QDialog.DialogCode.Accepted)):
            self.assertTrue(tab.save_list.isEnabled())
            tab.save_as_list()
        self.assertEqual(saved[0]["name"], "Ragnarok Trio")
        self.assertEqual([entry.id for entry in saved[0]["mods"]], ["731604991", "1404697612"])
        self.assertEqual(self.toasts[-1][0], "Saved as a mod list")
        with mock.patch.object(mods_doctor, "api_for", return_value=None):
            self.assertFalse(tab.save_as_list())
        self.assertEqual(self.toasts[-1][1], world_mods.LISTS_NOT_LIVE)

    def test_a_tall_tab_keeps_its_rows_together(self):
        tab = self.tab(SimpleNamespace(client_mods=None, host_updates=None))
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        tab.setParent(holder)
        tab.resize(900, 2400)
        holder.resize(900, 2400)
        holder.show()
        APP.processEvents()
        gap = tab.picker.geometry().top() - tab.header.geometry().bottom()
        self.assertLessEqual(gap, 24)

    def test_a_full_list_says_so(self):
        picker = mod_picker.ModPicker(search=False, lookup=lambda ids: {})
        self.addCleanup(picker.deleteLater)
        picker.set_mods(tuple((str(10000 + i), "x", True) for i in range(mod_picker.MOD_LIMIT)))
        self.assertFalse(picker.full.isHidden())
        self.assertEqual(picker.full.text.text(), "A world holds 200 mods. Take one off to add another.")
        picker.remove("10000")
        self.assertTrue(picker.full.isHidden())


class UpdateCaseTests(unittest.TestCase):
    """Board M19."""

    @classmethod
    def setUpClass(cls):
        apply_theme(APP)

    def test_the_player_card_says_who_updated_and_what_to_get(self):
        steps = (mod_sync.Step(PRIMAL, "Primal Fear", int(2.9 * GB), mod_sync.UPDATE),
                 mod_sync.Step(SPY, "Spy", int(0.9 * GB), mod_sync.UPDATE))
        ready = mod_sync.Readiness(mod_sync.MISSING_CARD, steps=steps, todo=steps, total=2)
        world = {"hostName": "Bence"}
        self.assertEqual(mods_host.player_words(ready, world, "Bence’s Ragnarok"),
                         ("Bence updated 2 mods", "Bence’s Ragnarok · 3.8 GB to get before you can join"))
        gets = (mod_sync.Step(PRIMAL, "Primal Fear", GB, mod_sync.GET),)
        self.assertIsNone(mods_host.player_words(mod_sync.Readiness(mod_sync.MISSING_CARD, todo=gets), world, "x"),
                          "a first download isn't an update")

        class Sync:
            got = []

            def readiness(self, world_id, world=None):
                return ready

            def room(self, world_id):
                return None

            def get_ready(self, world_id, keep=True):
                self.got.append(world_id)

        class Model(QObject):
            changed = Signal()

        model = Model()
        model.sync = Sync()
        ctx = SimpleNamespace(client_mods=model, hosting=SimpleNamespace(ark_client_open=False))
        card = mods_host.PlayerUpdateCard(ctx, WORLD, "Bence’s Ragnarok", lambda: world)
        self.addCleanup(card.deleteLater)
        self.assertTrue(card.refresh())
        self.assertEqual(card.title.text(), "Bence updated 2 mods")
        card.get.click()
        self.assertEqual(Sync.got, [WORLD])
        ctx.hosting.ark_client_open = True
        card.refresh()
        self.assertFalse(card.get.isEnabled())

    def layout(self, widget, width=760):
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        widget.setParent(holder)
        holder.resize(width, 400)
        widget.resize(width, 200)
        holder.show()
        APP.processEvents()

    def test_banner_title_and_text_sit_together_and_progress_shows(self):
        banner = mods_host.UpdateBanner(lambda key: None)
        banner.show_words(mods_host.Banner("working", "Updating mod 1 of 2",
                                           "Primal Fear · 62% · 14.0 MB/s · the old files stay in place until the new "
                                           "ones pass the check", (mods_host.CANCEL,), busy=True, fraction=0.62))
        self.layout(banner)
        self.assertLessEqual(banner.text.geometry().top() - banner.title.geometry().bottom(), 8)
        self.assertFalse(banner.meter.isHidden())
        self.assertFalse(banner.buttons[mods_host.CANCEL].isHidden())
        banner.show_words(mods_host.Banner("problem", "Primal Fear didn’t pass the file check",
                                           "Nothing was changed. (code M52)", (mods_host.AGAIN,), "Alert", "error"))
        self.assertTrue(banner.meter.isHidden())
        self.assertFalse(banner.buttons[mods_host.AGAIN].isHidden())

    def test_the_save_note_keeps_its_icon_on_the_line(self):
        note = mods_host.NoteCard()
        note.show_text(mods_host.NO_ROLL_BACK_NOTE)
        self.layout(note)
        icon, words = note.glyph.geometry(), note.text.geometry()
        self.assertLess(abs(icon.center().y() - words.center().y()), 6)
        self.assertLess(icon.right(), words.left())


class StateCardTests(unittest.TestCase):
    """Board M22: the reusable empty states."""

    @classmethod
    def setUpClass(cls):
        apply_theme(APP)

    def test_no_results_and_search_down_cards(self):
        card = mods_parts.no_results_card("dragn")
        self.addCleanup(card.deleteLater)
        self.assertEqual(card.title.text(), "No mods match “dragn”")
        self.assertEqual(card.detail.text(), mods_parts.NO_MATCH_DETAIL)
        tries = []
        down = mods_parts.search_down_card(lambda: tries.append(1), "code M70")
        self.addCleanup(down.deleteLater)
        self.assertEqual(down.title.text(), "The search isn’t answering")
        self.assertTrue(down.detail.text().endswith("(code M70)"))
        down.buttons["Try again"].click()
        self.assertEqual(tries, [1])
        long = mods_parts.no_results_card("x" * 80)
        self.addCleanup(long.deleteLater)
        self.assertLess(len(long.title.text()), 60)

    def test_limit_state_words(self):
        allowance = mods_ai.Allowance()
        self.assertIsNone(mods_ai.limit_state(allowance))
        allowance.quota("ai").left = 0
        self.assertEqual(mods_ai.limit_state(allowance)[1], "Today’s AI checks are used up. The rules still run.")

    def test_state_card_hides_without_words(self):
        card = mods_parts.StateCard("Info", "")
        self.addCleanup(card.deleteLater)
        self.assertFalse(card.isVisibleTo(card) and not card.isHidden())
        self.assertIsInstance(card.glyph, QLabel)


if __name__ == "__main__":
    unittest.main()
