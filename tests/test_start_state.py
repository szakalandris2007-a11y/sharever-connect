"""From the press of Start a world says Starting everywhere (0.5.0): its card and its own page, not only the
start card on Worlds. The page said "Ready", "Not running" and had no button but "…" for 25 seconds, until the
ARK process was there; and its Cancel start is the start card's own."""

import threading
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QLabel

from sharever_connect.ark_hosting import Phase
from sharever_connect.ark_worlds import World
from sharever_connect.social import SocialError
from sharever_connect.social_qt import SocialModel
from sharever_connect.views.common import HOSTING, WORLDS
from sharever_connect.views.start_steps import CANCEL_LATER
from sharever_connect.world_state import STARTING_HERE
from tests import test_ui
from tests.test_social import WORLD, WORLD_KEY, FakeClient, session

OTHER = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
OTHER_KEY = "e" * 32
LISTED = {"worldId": WORLD, "name": "Ragnarok Primal Fear", "mapId": "Ragnarok", "status": "not_started",
          "role": "owner", "hostDeviceId": "me", "hostIsThisDevice": True, "revision": 1}
SECOND = {**LISTED, "worldId": OTHER, "name": "Other Island", "mapId": "TheIsland"}


class SlowSite(FakeClient):
    """sharever.app that answers a Start only once ``go`` is set."""

    def __init__(self):
        super().__init__()
        self.go = threading.Event()
        self.refusal = None

    def answer(self, name, *args):
        self._call(name, *args)
        self.go.wait(20)
        if self.refusal is not None:
            raise self.refusal
        return 7

    def request_world(self, world_id, action, key):
        return self.answer("request_world", world_id, action)

    def claim_host(self, world_id, key, continue_from_last=False):
        return self.answer("claim_host", world_id, continue_from_last)


class OneWordTests(unittest.TestCase):
    def test_home_and_the_menu_say_starting_while_the_start_still_goes_on(self):
        from sharever_connect.ark_hosting import Evidence
        from sharever_connect.views.state import HostingView
        for kind, running, word in (("world.start", True, "Starting"), (None, True, "Needs attention"),
                                    ("world.start", False, "Needs attention"), ("world.stop", True, "Needs attention")):
            with self.subTest((kind, running)):
                jobs = SimpleNamespace(evidence=Evidence(phase=Phase.ATTENTION, process_running=running), web_kind=kind)
                self.assertEqual(HostingView(jobs, SimpleNamespace(busy=False)).status()[0], word)


class StartStateTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def open(self, listed=(LISTED, SECOND), kept=True):
        """Worlds with the listed worlds; ``kept``: they are on this PC's own list too (a web world run here)."""
        self.site = SlowSite()
        self.site.answers = {"worlds/list": {"worlds": list(listed)}}
        self.model = SocialModel(self.site, session(8))
        self.model.session.crew_replicas = self.model.session.app_parity = True
        self.addCleanup(self.model.close)
        self.addCleanup(self.site.go.set)
        window = self.make(test_ui.IDLE, social=self.model)
        self.toasts = []
        window.ctx.toast = lambda *args, **kwargs: self.toasts.append(args)
        window.guide.close_guide()
        self.hosting.deleted_worlds = MagicMock(return_value=[])
        self.hosting.web_worlds = (World(WORLD_KEY, "Ragnarok", LISTED["name"], "x", studio=True),
                                   World(OTHER_KEY, "TheIsland", SECOND["name"], "x", studio=True)) if kept else ()
        self.hosting.engine.worlds = {world.key: world for world in self.hosting.web_worlds}
        self.hosting.stop_starting = MagicMock(return_value=True)
        self.view = self.worlds_with(window)
        self.view.web.load()
        self.until(lambda: self.view.web.worlds and not self.model.busy)
        self.window, self.page = window, window.views[HOSTING]
        self.key, self.other = (("local", WORLD_KEY), ("local", OTHER_KEY)) if kept else (("web", WORLD), ("web", OTHER))
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        self.pump()
        return window

    def pump(self):
        for _ in range(4):
            self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def until(self, done, longest=5):
        end = time.monotonic() + longest
        while not done() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(done(), "it never happened")
        self.pump()

    def show(self, key):
        self.view.select(key)
        self.window.page_enter.tween.finish()
        self.pump()
        self.assertEqual(self.page.key, key)

    def test_a_world_another_pc_hosted_last_starts_here(self):
        away = {**LISTED, "status": "stopped", "hostDeviceId": "pc-2", "hostName": "Anna", "hostIsThisDevice": False,
                "hostOnline": True, "crewName": "Test crew"}
        for kept in (True, False):
            with self.subTest(kept=kept):
                self.open(listed=(away, SECOND), kept=kept)
                self.window.ctx.crew = SimpleNamespace(available=True, can_pull=True, starting=None, pulling=None, known={},
                                                       copy_for=lambda world: None, status=lambda world: "")
                self.window.resize(self.window.minimumSize())
                self.window.show()
                self.addCleanup(self.window.hide)
                self.view.web.draw()
                self.pump()
                self.show(self.key)
                page = self.page
                self.assertEqual(page.main.text(), "Start and join")
                self.assertTrue(page.main.isVisibleTo(page))
                for control in (page.main, page.more):   # whole, also in the smallest window
                    right = control.mapTo(self.window, control.rect().topRight()).x()
                    self.assertLess(right, self.window.width())
                    self.assertGreaterEqual(control.width(), control.minimumSizeHint().width())
                pressed = []
                self.view.web.start = lambda world, *more, **how: pressed.append(world["hostDeviceId"])
                page.main.click()
                self.assertEqual(pressed, ["pc-2"])
                self.show(self.other)      # hosted here: one Start, as before
                self.assertEqual(page.main.text(), "Start and join")
                shots = __import__("os").environ.get("SHAREVER_TEST_SHOTS")
                if shots:
                    self.show(self.key)
                    page.grab().save(f"{shots}/start_{'kept' if kept else 'web'}.png")

    def press(self):
        """Start on the world's own page; sharever.app hasn't answered."""
        self.show(self.key)
        self.assertEqual((self.page.state.text.text(), self.page.main.text()), ("Ready", "Start and join"))
        self.page.main.click()
        self.app.processEvents()

    def accept(self):
        self.site.go.set()
        self.until(lambda: self.view.web.started_here is not None and not self.model.busy)

    def command(self, kind):
        """The command worker's step for this world, as CommandJobs.tick tells it."""
        self.hosting.web_kind, self.hosting.web_world = kind, WORLD if kind else None
        self.hosting.changed.emit()
        self.pump()

    def step_fails(self, reason):
        """The step ended without the world up, as CommandJobs._finish tells it."""
        self.hosting.start_failure = {"step": 0, "reason": reason, "at": time.time(), "worldId": WORLD}
        self.command(None)

    def words(self, key):
        card = self.view.rows_by_key()[key]
        lines = [item.text() for item in card.findChildren(QLabel) if item.isVisibleTo(card)] + list(card.line.facts.said())
        said = [part for line in lines for part in line.split(" · ")]   # "The Island · on this PC"
        return said + [STARTING_HERE] * ({"Starting", "on this PC"} <= set(said))   # its state, and where

    def assert_button(self):
        """The header has its main button, or the Live tab's; an off one says why."""
        page = self.page
        shown = [b for b in (page.main, page.save, page.stop, page.stop_start, page.join) if b.isVisibleTo(page)]
        self.assertTrue(shown, "only … in the header")
        if shown == [page.main] and not page.main.isEnabled():
            self.assertTrue(page.why.isVisibleTo(page) and page.why.text())

    def assert_starting(self, cancel):
        page = self.page
        self.assertEqual((page.state.text.text(), page.meta.text()), ("Starting", STARTING_HERE))
        self.assertTrue(page.main.isVisibleTo(page))
        self.assertEqual((page.main.text(), page.main.isEnabled()), ("Cancel start", cancel))
        self.assertEqual(page.why.text() if page.why.isVisibleTo(page) else "", "" if cancel else CANCEL_LATER)
        self.assertEqual(self.view.rows_by_key()[self.key].tag.text.text(), "Starting")
        words = self.words(self.key)
        self.assertIn(STARTING_HERE, words)
        self.assertNotIn("Not started yet", " ".join(words))

    def assert_ready(self):
        page = self.page
        self.assertEqual(page.state.text.text(), "Ready")
        self.assertEqual((page.main.text(), page.main.isEnabled(), page.main.isVisibleTo(page)), ("Start and join", True, True))
        self.assertEqual(self.view.rows_by_key()[self.key].tag.text.text(), "Ready")
        self.assertNotIn(STARTING_HERE, self.words(self.key))

    # From the press ------------------------------------------------------------------------------
    def test_card_and_page_say_starting_before_the_site_answers(self):
        for kept in (True, False):
            with self.subTest(kept=kept):
                self.open(kept=kept)
                self.press()
                self.assertFalse(self.site.go.is_set())
                self.assertFalse(self.hosting.evidence.process_running)
                self.assert_starting(cancel=False)
                self.accept()
                self.assertFalse(self.view.steps.widget.isHidden())
                self.assert_starting(cancel=False)   # sharever.app has it: nothing runs here to end yet
                for kind, cancel in (("world.prepare", True), ("world.applyConfig", False), ("world.start", True)):
                    self.command(kind)
                    self.assert_starting(cancel)
                    self.command(None)               # between two steps
                    self.assert_starting(cancel=False)

    def test_a_start_pressed_on_the_website_shows_too(self):
        self.open()
        self.show(self.key)
        self.command("world.prepare")
        self.assertIsNone(self.view.web.started_here)
        self.assert_starting(cancel=True)

    def test_another_world_is_not_marked(self):
        self.open()
        self.press()
        for step in (lambda: None, self.accept, lambda: self.command("world.prepare")):
            step()
            self.assertEqual(self.view.rows_by_key()[self.other].tag.text.text(), "Ready")
            self.assertNotIn(STARTING_HERE, self.words(self.other))
            self.show(self.other)
            self.assertEqual(self.page.state.text.text(), "Ready")
            self.assertNotEqual(self.page.main.text(), "Cancel start")
            self.show(self.key)
            self.assertEqual(self.page.state.text.text(), "Starting")

    # Cancel start --------------------------------------------------------------------------------
    def test_cancel_from_the_page(self):
        """The steps are on the world's page too now, so there is one Cancel start, not one more on the list."""
        self.open()
        self.press()
        self.accept()
        self.command("world.prepare")
        control = self.page.main
        with patch("sharever_connect.views.worlds.confirm", return_value=False) as asked:
            control.click()
        self.assertEqual(asked.call_args[0][1], "Cancel this start?")
        self.hosting.stop_starting.assert_not_called()
        with patch("sharever_connect.views.worlds.confirm", return_value=True):
            control.click()
        self.hosting.stop_starting.assert_called_once_with()
        self.step_fails("You cancelled this start.")
        self.assert_ready()
        self.assertTrue(self.view.steps.failed, "the start card says it ended, not Asking Sharever…")

    def test_a_cancelled_start_is_ready_before_the_site_has_heard(self):
        self.open()
        self.press()
        self.site.answers["worlds/list"] = {"worlds": [{**LISTED, "status": "starting"}, SECOND]}
        self.accept()
        self.assertEqual(self.view.web.by_id()[WORLD]["status"], "starting")
        self.command("world.prepare")
        self.assert_starting(cancel=True)
        self.step_fails("You cancelled this start.")
        self.assert_ready()

    def test_the_live_header_cancels_a_web_start_while_hosting_is_busy(self):
        self.open()
        self.press()
        self.accept()
        self.hosting.busy = True
        self.hosting.evidence = replace(test_ui.IDLE, phase=Phase.STARTING, process_running=True, world=WORLD_KEY,
                                        map="Ragnarok")
        self.command("world.start")
        page = self.page
        self.assertTrue(page.is_live())
        self.assertEqual((page.state.text.text(), page.meta.text()), ("Starting", STARTING_HERE))
        self.assertTrue(page.stop_start.isVisibleTo(page) and page.stop_start.isEnabled())
        self.assertFalse(page.main.isVisibleTo(page), "one Cancel start, not two")
        page.refresh()
        self.assertTrue(page.stop_start.isEnabled(), "still on once the page refreshed")
        self.command("world.applyConfig")
        self.assertFalse(page.stop_start.isEnabled())
        self.assertEqual((page.why.isVisibleTo(page), page.why.text()), (True, CANCEL_LATER))

    # The end -------------------------------------------------------------------------------------
    def test_a_refused_start_is_ready_again_at_once(self):
        for kept in (True, False):
            with self.subTest(kept=kept):
                self.open(kept=kept)
                self.press()
                self.assert_starting(cancel=False)
                self.site.refusal = SocialError("server_error", 500)
                self.site.go.set()
                self.until(lambda: not self.view.web.starting and not self.model.busy)
                self.assert_ready()

    def test_a_failed_step_is_ready_again_at_once(self):
        self.open()
        self.press()
        self.accept()
        self.command("world.prepare")
        self.step_fails("Steam couldn’t download a mod.")
        self.assert_ready()
        self.assertIsNone(self.view.starting_key())
        self.assertTrue(self.view.steps.failed)

    def test_an_older_failure_does_not_end_a_new_start(self):
        self.open()
        self.hosting.start_failure = {"step": 0, "reason": "x", "at": time.time() - 30, "worldId": WORLD}
        self.press()
        self.accept()
        self.assert_starting(cancel=False)

    def test_a_start_the_site_never_sent_here_is_given_up_on_time(self):
        self.open()
        self.press()
        self.accept()
        name, _at, *rest = self.view.web.started_here
        self.view.web.started_here = (name, time.monotonic() - 1000, *rest)
        self.view.steps_tick()
        self.pump()
        self.assert_ready()

    def test_a_stopped_world_can_start_again_before_the_site_has_heard(self):
        self.open(listed=({**LISTED, "status": "stopping"}, SECOND))
        self.hosting.evidence = replace(test_ui.LIVE, world=WORLD_KEY, map="Ragnarok", join_target=None)
        self.hosting.changed.emit()
        self.show(self.key)
        self.assertEqual(self.page.state.text.text(), "Running")
        self.hosting.evidence = test_ui.IDLE
        self.hosting.changed.emit()
        self.pump()
        self.assert_ready()

    # The header's button ----------------------------------------------------------------------------
    def test_the_header_always_has_a_main_button(self):
        for status in ("draft", "not_started", "stopped", "preparing", "starting", "running", "stopping",
                       "host_offline", "needs_attention", "error", "stuck"):
            for kept in (True, False):
                for here in (True, False):
                    with self.subTest(status=status, kept=kept, here=here):
                        listed = {**LISTED, "status": status, "hostIsThisDevice": here}
                        if self.__dict__.get("window") is None or self.key[0] != ("local" if kept else "web"):
                            self.open(listed=(listed, SECOND), kept=kept)
                        self.site.answers["worlds/list"] = {"worlds": [listed, SECOND]}
                        self.view.web.loading = False
                        self.view.web.load()
                        self.until(lambda: not self.view.web.loading and not self.model.busy)
                        self.show(self.key)
                        self.assert_button()

    def test_the_page_stays_on_a_world_that_becomes_this_pcs_own(self):
        self.open(kept=False)
        self.press()
        self.accept()
        self.command("world.applyConfig")
        self.hosting.web_worlds = (World(WORLD_KEY, "Ragnarok", LISTED["name"], "x", studio=True),)
        self.command("world.start")
        self.key = ("local", WORLD_KEY)
        self.assertEqual(self.page.key, self.key)
        self.assert_starting(cancel=True)


class CommandWorldTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_the_command_worker_names_the_world_it_works_on(self):
        from sharever_connect.command_qt import CommandJobs
        lease = SimpleNamespace(snapshot=lambda: None)
        work = SimpleNamespace(lease=lease, claim=SimpleNamespace(kind="world.prepare",
                                                                  scope=SimpleNamespace(world_id=WORLD)))
        jobs = MagicMock(ticks=0, fences={}, _final_waits=None, _slow_due=False, _handover_dirty=False)
        jobs.worker.closed, jobs.worker.work = False, work
        jobs.hosting = SimpleNamespace(web_progress=None, web_kind=None, evidence=None)
        jobs.handover_log.live = False
        CommandJobs.tick(jobs)
        self.assertEqual((jobs.hosting.web_kind, jobs.hosting.web_world), ("world.prepare", WORLD))
        jobs._tell_pages.assert_called_once_with()
        CommandJobs._finish(jobs, work, SimpleNamespace(state="failed", detail="No."))
        self.assertEqual((jobs.hosting.web_kind, jobs.hosting.web_world), (None, None))
        self.assertEqual(jobs.hosting.start_failure["worldId"], WORLD)


class EditAfterStartTests(StartStateTests):
    """A world stays editable after it ran here (23 Dec: Settings and Mods turned read-only after the first start,
    because its card is then one of this PC's)."""
    locals().update({n: None for n in dir(StartStateTests) if n.startswith("test_")})

    def tabs(self, role="owner"):
        listed = {**LISTED, "role": role}
        answer = {"worldId": WORLD, "revision": 5, "role": role, "canEdit": True, "mapId": "Ragnarok", "settings": {},
                  "mods": [{"id": "731604991", "label": "Structures Plus", "enabled": True}]}
        self.open(listed=(listed, SECOND))
        self.site.answers["worlds/get"] = answer
        self.show(self.key)
        for name in ("settings", "mods", "people"):
            self.page.show_tab(name)
            self.pump()
        self.until(lambda: self.page.settings_tab.revision is not None and self.page.mods_tab.revision is not None)
        return self.page.settings_tab, self.page.mods_tab, self.page.people_tab

    def said(self, name):
        pane = self.page.panes[name]
        return " ".join(item.text() for item in pane.findChildren(QLabel) if not item.isHidden())

    def test_the_owner_edits_a_world_that_ran_here(self):
        settings, mods, people = self.tabs()
        self.assertTrue(settings.can_edit)
        self.assertTrue(mods.can_edit)
        self.assertEqual(people.role, "owner")

    def test_the_same_after_a_cancelled_a_failed_and_a_finished_start(self):
        self.tabs()
        for reason in ("You stopped this start.", "ARK closed while loading the map."):
            self.command("world.start")
            self.step_fails(reason)
            self.assertTrue(self.page.settings_tab.can_edit, reason)
            self.assertTrue(self.page.mods_tab.can_edit, reason)
        running = replace(test_ui.LIVE, world=WORLD_KEY, map="Ragnarok")
        for evidence in (running, replace(test_ui.IDLE, world=WORLD_KEY, map="Ragnarok")):
            self.hosting.evidence = evidence
            self.hosting.changed.emit()
            self.pump()
        self.page.show_tab("settings")
        self.pump()
        self.until(lambda: self.page.settings_tab is not None and self.page.settings_tab.revision is not None)
        self.assertTrue(self.page.settings_tab.can_edit)

    def test_an_admin_reads_and_the_reason_is_there(self):
        settings, mods, _people = self.tabs("admin")
        self.assertFalse(settings.can_edit)
        self.assertFalse(mods.can_edit)
        from sharever_connect.views.world_settings import READ_ONLY
        self.assertEqual(settings.status.text(), READ_ONLY)

    def test_a_world_sharever_app_hasnt_listed_yet_says_so(self):
        from sharever_connect.views.world_tabs import NOT_READ
        self.open(listed=(SECOND,))
        self.show(self.key)
        for name in ("settings", "mods", "people"):
            self.page.show_tab(name)
            self.assertIn(NOT_READ, self.said(name))

    def test_a_world_only_on_this_pc_stays_as_it_was(self):
        from sharever_connect.views.world_tabs import NOT_READ
        self.open()
        here = World("f" * 32, "TheIsland", "Only here", "x")
        self.hosting.worlds = (here,)
        self.hosting.engine.worlds = {**self.hosting.engine.worlds, here.key: here}
        self.view.signature = None
        self.view.refresh()
        self.pump()
        self.show(("local", here.key))
        self.assertEqual(self.page.edit_source(), ("local", here))
        self.assertNotIn(NOT_READ, self.said("mods"))
