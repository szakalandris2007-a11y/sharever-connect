"""0.5.4: a server's mod download is paused by the player, or by the start of another world, and goes on when the player
presses Continue. From the review of the first try (24 Dec): nothing goes on by itself, nothing of the rest is lost, a
paused download never counts as finished, and a mod taken out of the world meanwhile isn't downloaded."""

import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from sharever_connect.client_mods import SERVER_RUNNING
from sharever_connect.client_mods_qt import SERVER
from sharever_connect.mod_run import Run, RunNotes
from sharever_connect.preparation_io import PrepareCancelled, PrepareError
from sharever_connect.views import mods_interrupted, start_guard
from sharever_connect.views.mods import ServerLine
from sharever_connect.views.mods_interrupted import InterruptedCard
from tests.test_client_mods import OTHER, S_PLUS, SPYGLASS, WORLD
from tests.test_paused_download import Case as Base
from tests.test_paused_download import Engine as Slow


class Engine(Slow):
    """The install of ``stands`` stands still until it is stopped; ``wrong``: how it ends then."""

    stands, wrong = S_PLUS, None

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.reached = threading.Event()

    def install(self, number, cancel, report, progress=None):
        self.slow = number == self.stands
        if self.slow:
            self.reached.set()
            if self.wrong is not None:
                raise self.wrong
        return super().install(number, cancel, report, progress)


class Case(Base):
    def make(self, stands=S_PLUS):
        engine = Engine()
        engine.stands = stands
        model = super().make(engine)
        model.notes = RunNotes(self.tools)

        def end():
            model.close()
            for pool in (model.slow, model.quick):   # no note is being written when the folder goes
                pool.shutdown(wait=True)
        self.addCleanup(end)
        return model

    def running(self, model, world=WORLD):
        self.server.reached.clear()
        model.download(world, SERVER)
        self.settle(self.server.reached.is_set)

    def paused(self, model, world=WORLD):
        self.running(model, world)
        model.pause(world, SERVER)
        self.settle(lambda: model.job is None)
        self.settle(self.noted_as_paused)

    def noted_as_paused(self):
        notes = self.notes()   # read once: the file may be replaced between two looks
        return bool(notes) and notes[0].paused

    def notes(self):
        return RunNotes(self.tools).read()

    def go_on(self, model):
        self.server.stands = None
        self.assertTrue(model.continue_interrupted())
        self.settle(lambda: not model.continuing)
        self.settle(lambda: model.job is None and not model.queue)

    def left(self, model, world=WORLD):
        held = model.offer_of(world, SERVER)
        return held and held[1]


class Pause(Case):
    def test_a_pause_keeps_the_rest_and_continue_gets_only_that(self):
        model = self.make(SPYGLASS)
        self.paused(model)
        self.assertEqual(self.left(model), (SPYGLASS,), "S+ was in already")
        self.assertEqual(model.just_finished(WORLD, SERVER), "", "a paused download isn't a finished one")
        self.assertEqual(model.errors, {})
        self.assertFalse(model.server(WORLD).ready)
        for _ in range(20):
            self.app.processEvents()
        self.assertIsNone(model.job, "nothing goes on by itself")
        self.server.installs.clear()
        self.go_on(model)
        self.assertEqual(self.server.installs, [SPYGLASS])
        self.assertIsNone(self.left(model))
        self.settle(lambda: self.notes() == ())

    def test_continue_pressed_before_it_stood_still(self):
        model = self.make()
        self.running(model)
        self.server.stands = None
        model.pause(WORLD, SERVER)
        self.assertTrue(model.download(WORLD, SERVER))
        self.settle(lambda: model.job is None and not model.queue and not model.fresh_downloads)
        self.settle(lambda: model.server(WORLD).ready)
        self.assertIsNone(self.left(model))
        self.settle(lambda: self.notes() == ())

    def test_a_pause_as_the_last_mod_goes_in_leaves_nothing_on_offer(self):
        model = self.make()
        self.running(model)
        job = model.job
        model.pause(WORLD, SERVER)
        self.settle(lambda: model.job is None)
        job.ended = True   # its last mod went in at that very moment
        model.job = job
        model._finished(job, None)
        self.assertIsNone(self.left(model))
        self.settle(lambda: self.notes() == ())

    def test_closed_while_paused_it_is_offered_as_paused(self):
        model = self.make()
        self.paused(model)
        model.close()
        run = self.notes()[0]
        self.assertEqual((run.key, run.kind, run.paused, run.mods), (WORLD, SERVER, True, (S_PLUS, SPYGLASS)))
        again = super().make(self.server)
        again.look_for_interrupted()
        self.settle(lambda: again.interrupted)
        card = InterruptedCard(SimpleNamespace(client_mods=again, hosting=None), self.page())
        self.assertEqual((card.title.text(), card.text.text()), (mods_interrupted.PAUSED, "Ragnarok · 2 of 2 mods left"))

    def test_an_old_note_without_the_word_is_an_interrupted_one(self):
        notes = RunNotes(self.tools)
        notes.begin(Run(WORLD, SERVER, "Ragnarok", (S_PLUS,)))
        self.assertFalse(notes.read()[0].paused)

    def test_dismiss_and_cancel(self):
        model = self.make()
        self.paused(model)
        model.dismiss_offer(WORLD, SERVER)
        self.assertEqual(model.interrupted, ())
        self.settle(lambda: self.notes() == ())
        self.running(model)
        model.cancel()
        self.settle(lambda: model.job is None)
        self.assertEqual(model.interrupted, (), "Cancel is no pause")

    def page(self):
        page = QWidget()
        self.addCleanup(page.deleteLater)
        return page


class Review(Case):
    """The findings of the first try, one by one."""

    def test_a_second_run_of_the_same_world_loses_nothing(self):   # finding 2, way a
        model = self.make()
        self.paused(model)
        self.server.stands = None
        model.download_mod(WORLD, S_PLUS, SERVER)
        self.settle(lambda: model.job is None)
        self.settle(lambda: self.notes())
        self.assertIn(SPYGLASS, self.left(model) or ())
        self.assertIn(SPYGLASS, self.notes()[0].mods)
        self.go_on(model)
        self.assertTrue(model.server(WORLD).ready)

    def test_paused_with_a_second_run_waiting(self):   # finding 2, way b
        model = self.make()
        self.running(model)
        model.download_mod(WORLD, S_PLUS, SERVER)
        model.pause_for_start(OTHER)
        self.settle(lambda: model.job is None)
        self.assertEqual((model.queue, set(self.left(model))), ([], {S_PLUS, SPYGLASS}))
        self.assertEqual(len(model.interrupted), 1)

    def test_cancel_leaves_no_download_that_starts_by_itself(self):   # finding 3
        model = self.make()
        self.running(model)
        model.download(OTHER, SERVER)
        self.settle(lambda: model.queue)
        model.pause(OTHER, SERVER)
        model.cancel()
        self.settle(lambda: model.job is None)
        for _ in range(20):
            self.app.processEvents()
        self.assertIsNone(model.job)
        self.assertEqual(self.left(model, OTHER), (S_PLUS,))

    def test_a_mod_taken_out_of_the_world_meanwhile_is_not_downloaded(self):   # finding 5
        model = self.make()
        self.paused(model)
        model.lists[WORLD] = ((SPYGLASS,), model.lists[WORLD][1])
        self.server.installs.clear()
        self.go_on(model)
        self.assertEqual(self.server.installs, [SPYGLASS])

    def test_a_world_without_a_new_list_is_asked_about_before_continue(self):
        model = self.make()
        self.paused(model)
        self.social.replies[WORLD]["mods"] = [{"id": SPYGLASS, "enabled": True}]
        for forget in (lambda: model.lists.pop(WORLD), lambda: model.forget()):
            with self.subTest():
                forget()
        self.server.installs.clear()
        self.go_on(model)
        self.assertEqual(self.server.installs, [SPYGLASS])

    def test_continue_behind_a_download_of_one_of_its_mods_gets_the_rest(self):
        model = self.make()
        self.paused(model)
        self.server.reached.clear()
        gate = threading.Event()
        install = self.server.install
        self.server.stands = None
        with mock.patch.object(self.server, "install", lambda *args, **more: (self.server.reached.set(), gate.wait(10),
                                                                              install(*args, **more))[2]):
            model.download_mod(WORLD, S_PLUS, SERVER)
            self.settle(self.server.reached.is_set)
            self.assertTrue(model.continue_interrupted())
            self.settle(lambda: not model.continuing)
            self.assertEqual(model.queue, [(WORLD, (SPYGLASS,), SERVER)])
            gate.set()
            self.settle(lambda: model.job is None and not model.queue)
        self.settle(lambda: model.server(WORLD).ready)
        self.settle(lambda: self.notes() == ())

    def test_continues_late_answer_never_takes_another_worlds_offer(self):
        for gone in (False, True):
            with self.subTest(gone=gone):
                model = self.make()
                self.paused(model)
                gate = threading.Event()
                model._still_missing = lambda run: (gate.wait(10), (S_PLUS,) if gone else ())[1]
                model._gone = lambda run: gone
                self.assertTrue(model.continue_interrupted())
                self.running(model, OTHER)
                model.pause(OTHER, SERVER)
                gate.set()
                self.settle(lambda: not model.continuing and model.job is None)
                self.assertEqual(self.left(model, OTHER), (S_PLUS,))
                self.assertEqual(self.left(model), () if gone else None)
                self.assertEqual(len(model.interrupted), 2 if gone else 1)
                self.settle(lambda: [run.key for run in self.notes()] == [OTHER])

    def test_cancel_is_for_one_world_and_leaves_no_note(self):
        model = self.make()
        self.paused(model)
        self.running(model, OTHER)
        self.assertTrue(model.continue_interrupted())
        self.settle(lambda: model.queue)
        model.cancel(WORLD, SERVER)
        self.assertEqual((model.queue, model.job.world_id, model.job.stopped), ([], OTHER, False))
        self.settle(lambda: [run.key for run in self.notes()] == [OTHER])
        model.cancel(OTHER, SERVER)
        self.settle(lambda: model.job is None)
        self.settle(lambda: self.notes() == ())
        self.assertEqual(model.interrupted, ())

    def test_a_late_note_never_goes_from_a_run_or_an_offer(self):
        model = self.make()
        self.paused(model)
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.server.stands = S_PLUS
        model.quick.submit(gate.wait, 10)   # a slow look at the folders is under way
        self.server.reached.clear()
        model.download_mod(WORLD, S_PLUS, SERVER)
        self.settle(self.server.reached.is_set)
        model.cancel(WORLD, SERVER)
        self.settle(lambda: model.job is None)
        model.dismiss_offer(WORLD, SERVER)
        self.server.reached.clear()
        model._start(WORLD, (S_PLUS, SPYGLASS), SERVER)
        self.settle(self.server.reached.is_set)
        gate.set()
        model.quick.submit(lambda: None).result(10)
        self.assertEqual([run.key for run in self.notes()], [WORLD], "the run that goes now keeps its note")
        model.pause(WORLD, SERVER)
        self.settle(lambda: model.job is None)
        self.settle(self.noted_as_paused)

    def test_a_start_takes_its_own_waiting_download_along(self):
        model = self.make()
        self.running(model)
        model.download(OTHER, SERVER)
        self.settle(lambda: model.queue)
        model.pause_for_start(OTHER)
        self.settle(lambda: model.job is None)
        self.assertEqual((model.queue, [run.key for run, _rest in model.interrupted]), ([], [WORLD]))

    def test_ready_to_host_waits_for_the_newest_list(self):
        from sharever_connect.views.ready_host import FILES, ReadyToHost
        model = self.make()
        self.paused(model)
        self.server.stands = None
        model.forget()
        sent, call = [], self.social.call
        self.social.call = lambda path, body, then, *more, **named: sent.append((path, body, then, *more)) or True
        host = ReadyToHost.__new__(ReadyToHost)
        QObject.__init__(host)
        host.ctx = SimpleNamespace(client_mods=model, crew=SimpleNamespace(install=lambda: object()), social=None)
        host.now, host.timer, said = time.monotonic, None, []
        host.runs = {WORLD: {"world": {"worldId": WORLD, "modsCount": 2, "name": "Ragnarok"}, "latest": {}, "mods_asked": False}}
        host.states = {WORLD: {"state": "working", "step": FILES}}
        host._set = lambda _world, state, step, *_words: said.append(state)
        host.tick()
        host.tick()
        self.assertIn(WORLD, host.runs, "its mods are on their way, not paused")
        self.assertNotIn("failed", said)
        self.social.call = call
        for path, body, then, *more in sent:
            call(path, body, then, *more)
        self.settle(lambda: model.server(WORLD).ready)

    def test_a_worlds_own_start_leaves_no_offer_and_another_ones_does(self):   # finding 1
        for wrong in (PrepareError(SERVER_RUNNING), PrepareCancelled()):
            model = self.make()
            self.server.wrong = None
            self.running(model)
            model.pause_for_start(WORLD)
            self.assertFalse(model.job.stopped, "its own start takes the folder by itself")
            model.job.cancel.set()   # as the folder's lock does
            self.settle(lambda: model.job is None)
            self.assertEqual((model.interrupted, model.errors), ((), {}))
            self.server.wrong = wrong   # a start this PC was asked for from elsewhere
            model.download(WORLD, SERVER)
            self.settle(lambda: model.interrupted)
            self.assertEqual(self.left(model), (S_PLUS, SPYGLASS))
            self.assertEqual(model.errors, {})
            model.close()

    def test_an_offer_goes_when_the_mods_came_another_way(self):
        model = self.make()
        self.paused(model)
        self.server.stands = None
        for number in (S_PLUS, SPYGLASS):   # the world's own start put them in
            self.server.install(number, threading.Event(), lambda *_: None)
        model.check()
        self.settle(lambda: not model.interrupted)
        self.settle(lambda: self.notes() == ())

    def test_a_yes_at_start_pauses_every_other_worlds_download(self):
        model = self.make()
        self.running(model)
        model.download(OTHER, SERVER)
        self.settle(lambda: model.queue)
        said = []
        ctx = SimpleNamespace(client_mods=model)
        self.assertFalse(start_guard.allow_start(ctx, None, "third", "Fjord", lambda *words, **more: said.append(words)))
        self.assertEqual((model.interrupted, len(model.queue)), ((), 1), "Wait changes nothing")
        self.assertTrue(start_guard.allow_start(ctx, None, "third", "Fjord", lambda *words, **more: True))
        self.assertEqual({run.key for run, _ in model.interrupted}, {WORLD, OTHER})
        self.assertEqual((model.queue, model.job.stopped), ([], True))
        self.assertIn("pauses that", said[0][2])
        self.settle(lambda: model.job is None)


class Shown(Case):
    def line(self, model, active=False):
        self.hosting = SimpleNamespace(ark_client_open=False, active=lambda: active)
        ctx = SimpleNamespace(client_mods=model, hosting=self.hosting, open_view=lambda page: None)
        page = QWidget()
        self.addCleanup(page.deleteLater)
        line = ServerLine(ctx, WORLD, "Ragnarok")
        line.setParent(page)
        return line, InterruptedCard(ctx, page, running=True), InterruptedCard(ctx, page)

    def test_the_worlds_line_and_the_cards(self):
        model = self.make()
        line, mods, home = self.line(model)
        self.running(model)
        for shown in (line, mods, home):
            shown.refresh()
        self.assertFalse(line.pause.isHidden() or line.stop.isHidden())
        self.assertEqual(mods.title.text(), mods_interrupted.RUNS)
        self.assertFalse(mods.isHidden() or mods.pause_button.isHidden())
        self.assertTrue(home.isHidden(), "Home shows what needs the player, not a download that runs")
        mods.pause_button.click()
        line.refresh()
        self.assertEqual(line.status.text(), "Server: mod download paused · 2 of 2 mods left")
        self.assertEqual(line.ready.text(), "Continue")
        self.assertTrue(line.pause.isHidden())
        self.settle(lambda: model.job is None)
        for card in (mods, home):
            card.refresh()
            self.assertEqual(card.title.text(), mods_interrupted.PAUSED)
            self.assertTrue(card.pause_button.isHidden())
            self.assertTrue(card.continue_button.isEnabled())
        self.server.stands = None
        line.ready.click()
        self.settle(lambda: model.server(WORLD).ready and model.job is None)
        line.refresh()
        self.assertTrue(line.ready.isHidden())
        self.assertNotIn("paused", line.status.text())

    def test_no_continue_while_a_world_runs(self):
        model = self.make()
        self.paused(model)
        line, mods, _home = self.line(model, active=True)
        self.assertFalse(line.ready.isEnabled())
        self.assertEqual(line.offer.text(), mods_interrupted.WORLD_RUNS)
        self.assertFalse(mods.continue_button.isEnabled())
        self.assertEqual(mods.blocked.text(), mods_interrupted.WORLD_RUNS)
        mods.go_on()
        self.assertIsNone(model.job)


if __name__ == "__main__":
    unittest.main()
