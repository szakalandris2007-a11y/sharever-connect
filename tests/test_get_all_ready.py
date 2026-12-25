"""Download all, on a mod list's page (build26): one press queues every mod of the list this PC still needs
through the model's own job (client_mods_qt.ClientModsModel), with one bar, Pause and Cancel as words, and a word
on each mod's row. Nothing starts by itself."""

import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect.client_mods import ARK_OPEN, BY_CONNECT, MISSING, READY, UPDATE, ModInfo, ModState
from sharever_connect.client_mods_qt import GAME, ClientModsModel
from sharever_connect.components import install_guard
from sharever_connect.mod_sync import Scan, list_on_pc
from sharever_connect.preparation_io import PrepareCancelled, PrepareError
from sharever_connect.views import mods_get_all
from tests import layout_fit
from tests.test_client_mods import FakeSocial
from tests.test_mods_lists_boards import Boards
from tests.test_mods_page import PRIMAL, S_PLUS, SPYGLASS

GB, MB = 1024 ** 3, 1024 ** 2
WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"


class Engine:
    """ClientMods as the model's job uses it: what is here, and installs that can be held, fail or write."""

    def __init__(self, present=(), updates=()):
        self.present, self.updates = set(present), set(updates)
        self.installs, self.asked = [], []
        self.fail = {}                 # mod id -> the words of its failure
        self.gates = {}                # mod id -> threading.Event its install waits for
        self.write = {}                # mod id -> bytes Steam's tool has written when the install is held
        self.written = 0
        self.folder = Path("C:/Games/ARK/ShooterGame/Content/Mods")

    def states(self, numbers, details):
        self.asked.append(tuple(numbers))
        out = []
        for number in numbers:
            info = details.get(number) or ModInfo(number)
            state = UPDATE if number in self.updates else READY if number in self.present else MISSING
            out.append(ModState(number, info.title, info.size, state, BY_CONNECT if state != MISSING else None))
        return out

    def downloaded_bytes(self):
        return self.written

    def install(self, number, cancel, report, progress=None, keep=True):
        self.written += self.write.get(number, 0)
        if progress is not None:
            progress()
        gate = self.gates.get(number)
        if gate is not None:
            gate.wait(8)
        if cancel.is_set():
            raise PrepareCancelled("stopped")
        if number in self.fail:
            raise PrepareError(self.fail[number])
        self.installs.append(number)
        self.present.add(number)
        self.updates.discard(number)


class Case(Boards):
    """A list of S+ (here), Primal Fear (2 GB, missing) and Awesome Spyglass (500 MB, missing)."""

    SIZES = {S_PLUS.id: 50 * MB, PRIMAL.id: 2 * GB, SPYGLASS.id: 500 * MB}

    def setUp(self):
        super().setUp()
        self.app = QApplication.instance()
        self.engine = Engine(present=(S_PLUS.id,))
        self.model = ClientModsModel(FakeSocial({}), "C:/tools", find_game=lambda: Path("C:/Games/ARK"),
                                     details=lambda numbers: {}, engine=lambda tools, root: self.engine)
        self.model.details = {mod_id: ModInfo(mod_id, "", size, "v1") for mod_id, size in self.SIZES.items()}
        self.model._engine()
        self.hosting = SimpleNamespace(ark_client_open=False)
        self.ctx.client_mods, self.ctx.hosting = self.model, self.hosting
        self.addCleanup(self.drain)

    def drain(self):
        for gate in self.engine.gates.values():
            gate.set()
        self.model.cancel()
        deadline = time.monotonic() + 8
        while self.model.job is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.model.close()

    def settle(self, until, timeout=8):
        deadline = time.monotonic() + timeout
        while not until() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertTrue(until(), "the mods work did not finish")

    def open(self, mods=(S_PLUS, PRIMAL, SPYGLASS)):
        made, screen = self.open_mine(mods=mods)
        return screen, screen.get_all

    def shown(self, widget):
        return widget.isVisibleTo(self.view)

    def hold(self, mod_id):
        gate = self.engine.gates[mod_id] = threading.Event()
        return gate

    def status(self, screen, mod):
        row = screen.rows[mod.id]
        return row.state[0]

    def idle(self, bar):
        return self.model.job is None and bar.state != mods_get_all.RUNNING


class TheButton(Case):
    def test_it_counts_the_mods_this_pc_still_needs_and_their_size(self):
        screen, bar = self.open()
        self.assertTrue(self.shown(bar.start_button))
        self.assertEqual(bar.start_button.text(), "Download 2 mods · 2.5 GB")
        self.assertEqual(bar.start_button.property("kind"), "primary")
        self.assertFalse(self.shown(bar.all_ready))
        self.assertFalse(self.shown(bar.meter))

    def test_one_mod_and_an_unknown_size(self):
        del self.model.details[SPYGLASS.id]
        screen, bar = self.open(mods=(S_PLUS, SPYGLASS))
        self.assertEqual(bar.start_button.text(), "Download 1 mod")
        self.model.details[SPYGLASS.id] = ModInfo(SPYGLASS.id, "", 500 * MB, "v1")
        screen.read_on_pc(force=True)
        self.assertEqual(bar.start_button.text(), "Download 1 mod · 500 MB")

    def test_a_mod_older_than_steams_counts_too(self):
        self.engine.present.add(PRIMAL.id)
        self.engine.updates.add(PRIMAL.id)
        screen, bar = self.open(mods=(S_PLUS, PRIMAL))
        self.assertEqual(bar.start_button.text(), "Download 1 mod · 2 GB")

    def test_nothing_starts_by_itself(self):
        screen, bar = self.open()
        for _ in range(5):
            self.app.processEvents()
        self.model.changed.emit()
        self.assertIsNone(self.model.job)
        self.assertEqual(self.model.queue, [])
        self.assertEqual(self.engine.installs, [])
        self.assertEqual(bar.state, mods_get_all.IDLE)

    def test_all_ready_hides_the_button_and_says_so(self):
        self.engine.present.update((PRIMAL.id, SPYGLASS.id))
        screen, bar = self.open()
        self.assertFalse(self.shown(bar.start_button))
        self.assertTrue(self.shown(bar.all_ready))
        self.assertEqual(bar.all_ready.text(), "All 3 mods ready")

    def test_without_ark_on_this_pc_there_is_nothing_to_press(self):
        self.model.engine = None
        self.model.find_game = lambda: None
        self.model.looked = False
        screen, bar = self.open()
        self.assertFalse(self.shown(bar))

    def test_a_settings_profile_has_no_download(self):
        screen, bar = self.open()
        screen.kind = "settings"
        bar.refresh()
        self.assertFalse(self.shown(bar))

    def test_words_not_icons_and_no_tab_focus(self):
        screen, bar = self.open()
        for control in (bar.start_button, bar.pause_button, bar.resume_button, bar.cancel_button,
                        screen.rows[PRIMAL.id].retry):
            self.assertTrue(control.text().strip(), "a word, never an icon alone")
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual((bar.pause_button.text(), bar.resume_button.text(), bar.cancel_button.text()),
                         ("Pause", "Resume", "Cancel"))


class TheRun(Case):
    def test_one_press_gets_every_missing_mod_through_the_models_own_job(self):
        screen, bar = self.open()
        gate = self.hold(PRIMAL.id)
        bar.start_button.click()
        job = self.model.job
        self.assertIsNotNone(job, "the model's own job: no second downloader")
        self.assertEqual((job.world_id, job.kind, job.numbers),
                         (mods_get_all.run_key(screen.item.id), GAME, (PRIMAL.id, SPYGLASS.id)))
        self.assertEqual(self.engine.installs, [], "nothing is done on the UI thread")
        gate.set()
        self.settle(lambda: self.idle(bar))
        self.assertEqual(self.engine.installs, [PRIMAL.id, SPYGLASS.id], "in the list's order")
        self.assertFalse(self.shown(bar.start_button))
        self.assertFalse(self.shown(bar.meter))
        self.assertEqual(bar.all_ready.text(), "All 3 mods ready")
        self.assertTrue(self.shown(bar.all_ready))
        self.assertEqual([self.status(screen, mod) for mod in (S_PLUS, PRIMAL, SPYGLASS)], ["", "", ""])
        self.assertEqual(self.model.errors, {})

    def test_one_bar_and_a_word_on_each_row_while_it_runs(self):
        screen, bar = self.open()
        first, second = self.hold(PRIMAL.id), self.hold(SPYGLASS.id)
        self.engine.write[PRIMAL.id] = int(0.4 * 2 * GB)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and self.model.job.done > 0)
        self.assertFalse(self.shown(bar.start_button))
        self.assertTrue(self.shown(bar.meter))
        self.assertTrue(self.shown(bar.pause_button))
        self.assertTrue(self.shown(bar.cancel_button))
        self.assertFalse(self.shown(bar.resume_button))
        self.assertEqual(bar.line.text(), "Downloading · 1 of 2 · 819 MB of 2.5 GB · Estimating…")
        self.assertAlmostEqual(bar.meter.value, 0.8 / 2.5, delta=0.01)
        self.assertEqual([self.status(screen, mod) for mod in (S_PLUS, PRIMAL, SPYGLASS)],
                         ["Ready", "Downloading 40%", "Waiting"])
        first.set()
        self.settle(lambda: self.model.job is not None and self.model.job.index == 1
                    and not self.model.job.checking)
        self.model.changed.emit()
        self.assertEqual(bar.line.text(), "Downloading · 2 of 2 · 2 of 2.5 GB · Estimating…")
        self.assertEqual([self.status(screen, mod) for mod in (S_PLUS, PRIMAL, SPYGLASS)],
                         ["Ready", "Ready", "Downloading"])
        second.set()
        self.settle(lambda: self.idle(bar))
        self.assertEqual(bar.all_ready.text(), "All 3 mods ready")

    def test_without_sizes_the_bar_counts_mods(self):
        del self.model.details[SPYGLASS.id]
        screen, bar = self.open()
        gate = self.hold(PRIMAL.id)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and not self.model.job.checking)
        self.model.changed.emit()
        self.assertEqual(bar.line.text(), "Downloading · 1 of 2")
        gate.set()
        self.settle(lambda: self.idle(bar))

    def test_pause_stops_after_what_is_in_and_resume_carries_on(self):
        screen, bar = self.open()
        second = self.hold(SPYGLASS.id)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and self.model.job.index == 1)
        bar.pause_button.click()
        self.assertTrue(bar.line.text().startswith("Pausing · "))
        self.assertFalse(bar.pause_button.isEnabled())
        second.set()
        self.settle(lambda: self.model.job is None)
        self.assertEqual(bar.state, mods_get_all.PAUSED)
        self.assertEqual(bar.line.text(), "Paused · 1 of 2 · 2 of 2.5 GB")
        self.assertTrue(self.shown(bar.resume_button))
        self.assertTrue(self.shown(bar.cancel_button))
        self.assertFalse(self.shown(bar.pause_button))
        self.assertFalse(self.shown(bar.start_button))
        self.assertEqual(self.engine.installs, [PRIMAL.id])
        self.assertEqual([self.status(screen, mod) for mod in (PRIMAL, SPYGLASS)], ["Ready", "Waiting"])
        self.assertEqual(self.model.errors, {}, "a pause is no error")
        del self.engine.gates[SPYGLASS.id]
        bar.resume_button.click()
        self.settle(lambda: self.idle(bar))
        self.assertEqual(self.engine.installs, [PRIMAL.id, SPYGLASS.id])
        self.assertEqual(bar.all_ready.text(), "All 3 mods ready")

    def test_cancel_stops_and_offers_the_rest_again(self):
        screen, bar = self.open()
        second = self.hold(SPYGLASS.id)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and self.model.job.index == 1)
        bar.cancel_button.click()
        second.set()
        self.settle(lambda: self.idle(bar))
        self.assertEqual(bar.state, mods_get_all.IDLE)
        self.assertEqual(self.engine.installs, [PRIMAL.id], "what was in stays")
        self.assertTrue(self.shown(bar.start_button))
        self.assertEqual(bar.start_button.text(), "Download 1 mod · 500 MB")
        self.assertFalse(self.shown(bar.problem))
        self.assertFalse(self.shown(bar.meter))

    def test_cancel_while_paused_goes_back_to_the_button(self):
        screen, bar = self.open()
        gate = self.hold(PRIMAL.id)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None)
        bar.pause_button.click()
        gate.set()
        self.settle(lambda: self.model.job is None)
        self.assertEqual(bar.state, mods_get_all.PAUSED)
        bar.cancel_button.click()
        self.assertEqual(bar.state, mods_get_all.IDLE)
        self.assertEqual(bar.start_button.text(), "Download 2 mods · 2.5 GB")
        self.assertTrue(self.shown(bar.start_button))

    def test_a_failed_mod_says_failed_with_try_again_on_its_row(self):
        screen, bar = self.open()
        self.engine.fail[SPYGLASS.id] = "Steam didn’t answer."
        bar.start_button.click()
        self.settle(lambda: self.idle(bar))
        row = screen.rows[SPYGLASS.id]
        self.assertEqual(self.status(screen, SPYGLASS), "Failed")
        self.assertTrue(self.shown(row.retry))
        self.assertEqual(row.retry.text(), "Try again")
        self.assertFalse(self.shown(screen.rows[PRIMAL.id].retry))
        self.assertEqual(self.status(screen, PRIMAL), "")
        self.assertTrue(self.shown(bar.problem))
        self.assertEqual(bar.problem.text(), "Not all mods for Starter downloaded. Steam didn’t answer.",
                         "the model's own words for the failure")
        self.assertEqual(bar.start_button.text(), "Download 1 mod · 500 MB")
        self.engine.fail.clear()
        row.retry.click()
        self.settle(lambda: self.idle(bar))
        self.assertEqual(self.engine.installs, [PRIMAL.id, SPYGLASS.id])
        self.assertEqual(bar.all_ready.text(), "All 3 mods ready")
        self.assertFalse(self.shown(bar.problem))
        self.assertFalse(self.shown(row.retry))
        self.assertEqual(self.status(screen, SPYGLASS), "")

    def test_a_screen_opened_during_the_run_shows_it(self):
        screen, bar = self.open()
        gate = self.hold(PRIMAL.id)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and not self.model.job.checking)
        self.view.close_list()
        self.view.show_tab("mine")
        card = next(card for card in self.cards("mine") if card.item.id == screen.item.id)
        card.more("Open")
        again = self.view.screen.get_all
        self.assertIsNot(again, bar)
        self.assertEqual(again.state, mods_get_all.RUNNING)
        self.assertTrue(self.shown(again.pause_button))
        self.assertFalse(self.shown(again.start_button))
        gate.set()
        self.settle(lambda: self.idle(again))
        self.assertEqual(again.all_ready.text(), "All 3 mods ready")


class Checks(Case):
    def scan(self, free):
        return Scan({}, {}, ark_drive="C:", ark_free=free, tools_drive="C:", tools_free=free)

    def test_too_little_free_space_says_so_and_starts_nothing(self):
        scan = self.scan(1 * GB)
        self.model.sync = SimpleNamespace(scan=scan, scan_work=lambda engine, lists: scan, scanned=lambda s: None)
        screen, bar = self.open()
        bar.start_button.click()
        self.assertIsNone(self.model.job)
        self.assertEqual(self.engine.installs, [])
        self.assertTrue(self.shown(bar.problem))
        self.assertIn("C: has 1.0 GB free", bar.problem.text())
        self.assertTrue(bar.problem.text().startswith("Needs "))
        self.assertTrue(self.shown(bar.start_button), "the same press again, once there is room")
        self.model.sync = None

    def test_enough_free_space_starts(self):
        scan = self.scan(200 * GB)
        self.assertIsNone(mods_get_all.shortage(
            [mods_get_all.Step(PRIMAL.id, "", 2 * GB, mods_get_all.GET)], scan))
        screen, bar = self.open()
        self.assertIsNone(bar.short([PRIMAL.id, SPYGLASS.id]), "no scan yet: the downloader's own check holds")

    def test_the_downloaders_own_space_error_is_shown(self):
        screen, bar = self.open()
        self.engine.fail[PRIMAL.id] = "Not enough free space on C: (code P01)."
        bar.start_button.click()
        self.settle(lambda: self.idle(bar))
        self.assertIn("free space", bar.problem.text())
        self.assertEqual(self.status(screen, PRIMAL), "Failed")
        self.assertEqual(self.status(screen, SPYGLASS), "", "the rest is offered again by the button")
        self.assertEqual(bar.start_button.text(), "Download 2 mods · 2.5 GB")

    def test_ark_open_blocks_the_press(self):
        self.hosting.ark_client_open = True
        screen, bar = self.open()
        self.assertFalse(bar.start_button.isEnabled())
        self.assertTrue(self.shown(bar.blocked))
        self.assertEqual(bar.blocked.text(), ARK_OPEN)
        self.assertFalse(bar.start())
        self.assertIsNone(self.model.job)
        self.hosting.ark_client_open = False
        bar.moved()
        self.assertTrue(bar.start_button.isEnabled())
        self.assertFalse(self.shown(bar.blocked))

    def test_behind_another_download_it_waits_and_cancel_leaves_the_other_alone(self):
        screen, bar = self.open()
        gate = self.hold("111")
        self.model._start(WORLD, ("111",), GAME)
        bar.start_button.click()
        self.assertEqual(self.model.job.world_id, WORLD)
        self.assertEqual([entry[0] for entry in self.model.queue], [bar.key()])
        self.assertEqual(bar.line.text(), mods_get_all.OTHER_FIRST)
        self.assertEqual([self.status(screen, mod) for mod in (PRIMAL, SPYGLASS)], ["Waiting", "Waiting"])
        bar.cancel_button.click()
        self.assertEqual(self.model.queue, [])
        self.assertFalse(self.model.job.cancel.is_set(), "the other world's download carries on")
        self.assertEqual(bar.state, mods_get_all.IDLE)
        self.assertTrue(self.shown(bar.start_button))
        gate.set()
        self.settle(lambda: self.model.job is None)
        self.assertEqual(self.engine.installs, ["111"])


class Model(Case):
    def test_download_list_refuses_nothing_to_do_and_a_missing_engine(self):
        self.assertFalse(self.model.download_list("list:x", ()))
        self.assertFalse(self.model.download_list("list:x", ("111111111",)), "a built-in mod needs no download")
        self.assertFalse(self.model.download_list("", (PRIMAL.id,)))
        self.model.engine = None
        self.assertFalse(self.model.download_list("list:x", (PRIMAL.id,)))
        self.assertIsNone(self.model.job)

    def test_the_same_run_is_not_queued_twice(self):
        gate = self.hold(PRIMAL.id)
        self.assertTrue(self.model.download_list("list:x", (PRIMAL.id,), "Pack"))
        self.assertTrue(self.model.download_list("list:x", (PRIMAL.id,), "Pack"))
        self.assertEqual(self.model.queue, [])
        gate.set()
        self.settle(lambda: self.model.job is None)
        self.assertEqual(self.engine.installs, [PRIMAL.id])

    def test_list_on_pc_says_each_mods_state(self):
        found = list_on_pc(self.engine, [S_PLUS.id, PRIMAL.id], self.model.details)
        self.assertEqual(found.states, {S_PLUS.id: READY, PRIMAL.id: MISSING})
        self.assertEqual(list_on_pc(None, [S_PLUS.id], {}).states, {})


class Fit(Case):
    def test_the_run_fits_a_small_and_a_4k_window(self):
        # As in the app: its guard gives every label a minimum width of 1, so a row too short for its words cuts them.
        # Without it (this module alone) the words could not be cut, and only the full run saw that they were.
        install_guard(self.app)
        screen, bar = self.open()
        gate = self.hold(PRIMAL.id)
        self.engine.write[PRIMAL.id] = GB
        self.view.show()
        self.addCleanup(self.view.hide)
        self.engine.fail[SPYGLASS.id] = "Steam’s download tool stopped before the mod was whole. " * 3
        for running in (False, True, None):   # the button, the run, and a failed mod with its words
            if running:
                bar.start_button.click()
                self.settle(lambda: self.model.job is not None and self.model.job.done > 0)
            elif running is None:
                gate.set()
                self.settle(lambda: self.idle(bar))
                self.assertTrue(self.shown(screen.rows[SPYGLASS.id].retry))
                self.assertTrue(self.shown(bar.problem))
            # the page scrolls down inside the window, never across: tall enough here, the widths are the test
            for width, height in ((752, 1400), (1180, 1400), (3840, 2160)):
                self.view.resize(width, height)
                for _ in range(4):
                    self.app.processEvents()
                found = [problem for problem in layout_fit.problems(self.view)]
                self.assertEqual(found, [], f"{width}x{height}, running={running}")
        self.assertTrue(all(control.text() for control in bar.findChildren(QPushButton)))
        gate.set()
        self.settle(lambda: self.idle(bar))


if __name__ == "__main__":
    unittest.main()
