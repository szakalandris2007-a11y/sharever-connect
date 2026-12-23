"""Every notice's button goes where its problem gets fixed, and a notice about a condition marks itself resolved
once the condition is gone (21 Dec, the owner: "Sign in to Sharever again" opened Hosting, and stayed in the bell 31
minutes after he had signed in)."""

import unittest
from dataclasses import replace
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from sharever_connect.ark_hosting import Evidence, Phase
from sharever_connect.device_session import ConnectionState
from sharever_connect.network_link import PROBLEMS, NetworkStatus, WorldNetwork
from sharever_connect.views import notify
from sharever_connect.views.common import DIAGNOSTICS, HOME, HOSTING, WORLDS

SIGNAL = SimpleNamespace(connect=lambda *_: None)
LIVE = Evidence(phase=Phase.PLAYING, process_running=True, world="island", players=1)
STOPPED = Evidence(phase=Phase.STOPPED, process_running=False)


def with_problem(evidence, problem):
    world = WorldNetwork("w", "host", (), "on", 0, problem, 0)
    return replace(evidence, network=NetworkStatus(state="running", worlds=(world,), members=(), problem=problem,
                                                   firewall="ok"))


class View:
    def __init__(self, evidence):
        self.evidence = evidence

    def status(self):
        phase = self.evidence.phase
        if phase in (Phase.READY, Phase.PLAYING):
            return ("Hosting",)
        if phase in (Phase.ATTENTION, Phase.CRASHED):
            return ("Needs attention",)
        return ("Stopped",)

    @property
    def running(self):
        return bool(self.evidence.process_running)

    def world_title(self):
        return "Island"


class Window:
    def __init__(self):
        self.went = []

    def show_signin(self, reason=None):
        self.went.append(("signin", None))

    def take_me_there(self, page, target=None):
        self.went.append((page, target))


class Harness:
    def __init__(self, evidence=STOPPED, state=ConnectionState.CONNECTED):
        self.window = Window()
        self.view = View(evidence)
        self.opened = []
        self.prep = SimpleNamespace(busy=False, ready=False, failed=False, result="Disk full.", changed=None)
        self.ctx = SimpleNamespace(view=self.view, hosting=SimpleNamespace(busy=False, changed=SIGNAL, completed=SIGNAL), preparation=None, window=self.window,
                                   device=SimpleNamespace(connection=SimpleNamespace(state=state)),
                                   open_view=self.opened.append)
        ui = SimpleNamespace(notifications=True, notify_players=True, invited=True, hosted=True,
                             set=lambda **_: None)
        self.notifier = notify.Notifier(self.ctx, ui)
        self.now = [0.0]
        self.notifier.clock = lambda: self.now[0]
        self.notes, self.resolved = [], []
        self.notifier.noted.connect(self.notes.append)
        self.notifier.resolved.connect(self.resolved.append)

    def show(self, evidence, times=1):
        self.view.evidence = evidence
        for _ in range(times):
            self.notifier.check()

    def last(self, kind):
        return next(note for note in reversed(self.notes) if note.kind == kind)

    def press(self, kind):
        """What the notice's button opened: (page, target)."""
        self.window.went.clear()
        self.opened.clear()
        self.last(kind).run()
        return self.window.went[-1] if self.window.went else (self.opened[-1], None)

    def network_problem(self, problem, state=ConnectionState.CONNECTED):
        self.ctx.device.connection.state = state
        self.show(with_problem(LIVE, ""))
        self.now[0] += 1000
        self.show(with_problem(LIVE, problem))
        self.now[0] += 60
        self.show(with_problem(LIVE, problem))
        return self.last("network_problem")


class TargetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_sign_in_again_opens_the_sign_in_screen_not_hosting(self):
        harness = Harness()
        note = harness.network_problem(PROBLEMS["unauthorized"], ConnectionState.RECONNECT)
        self.assertEqual(note.action, "Sign in")
        self.assertEqual(harness.press("network_problem"), ("signin", None))
        self.assertNotEqual(note.page, HOSTING)

    def test_once_signed_in_again_it_opens_homes_status_instead(self):
        harness = Harness()
        harness.network_problem(PROBLEMS["unauthorized"], ConnectionState.RECONNECT)
        harness.ctx.device.connection.state = ConnectionState.CONNECTED
        self.assertEqual(harness.press("network_problem"), (HOME, "ready"))

    def test_every_notice_kind_goes_where_it_gets_fixed(self):
        expected = {
            PROBLEMS["start"]: (DIAGNOSTICS, "diagnostics"),
            PROBLEMS["netd"]: (DIAGNOSTICS, "diagnostics"),
            PROBLEMS["key_in_use"]: (DIAGNOSTICS, "diagnostics"),
            PROBLEMS["forbidden"]: (WORLDS, None),
            PROBLEMS["not_running"]: (WORLDS, None),
            PROBLEMS["port"]: (HOSTING, None),
            PROBLEMS["offline"]: (HOSTING, None),
            PROBLEMS["firewall"]: (HOSTING, None),
            PROBLEMS["restarting"]: (HOSTING, None),
            PROBLEMS["backend"]: (HOSTING, None),
            PROBLEMS["rate_limited"]: (HOSTING, None),
        }
        self.assertEqual(set(expected) | {PROBLEMS["unauthorized"]}, set(PROBLEMS.values()), "every problem has a place")
        for problem, place in expected.items():
            with self.subTest(problem=problem[:30]):
                harness = Harness()
                harness.network_problem(problem)
                self.assertEqual(harness.press("network_problem"), place)
        harness = Harness(LIVE)
        harness.show(STOPPED)   # stopped by itself
        self.assertEqual(harness.press("crashed"), (DIAGNOSTICS, "diagnostics"))
        harness = Harness(LIVE)
        harness.show(replace(LIVE, phase=Phase.ATTENTION))
        self.assertEqual(harness.press("attention"), (HOSTING, None))
        harness = Harness()
        harness.ctx.preparation = harness.prep
        harness.notifier.preparing = True
        harness.prep.failed = True
        harness.notifier.check_preparation()
        self.assertEqual(harness.press("files_failed"), (HOME, "ready"))
        harness.notifier.preparing = True
        harness.prep.failed, harness.prep.ready = False, True
        harness.notifier.check_preparation()
        self.assertEqual(harness.press("files_ready"), (WORLDS, None))
        harness = Harness()
        harness.notifier.saving = True
        harness.notifier.completed((), "Disk full.", "save")
        self.assertEqual(harness.press("save_failed"), (HOSTING, None))
        harness.notifier.stop_expected = True
        harness.notifier.completed((), "Disk full.", "stop")
        self.assertEqual(harness.press("stop_failed"), (HOSTING, None))
        harness.notifier.completed((), "Odd.", "start")
        self.assertEqual(harness.press("failed"), (HOSTING, None))


class ResolveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_network_problem_resolves_when_it_clears_or_the_network_goes_quiet(self):
        harness = Harness()
        harness.network_problem(PROBLEMS["unauthorized"], ConnectionState.RECONNECT)
        harness.show(LIVE)   # no network at all now (signed out, nothing carried)
        self.assertEqual(harness.resolved, ["network_problem"])
        harness = Harness()
        harness.network_problem(PROBLEMS["offline"])
        harness.show(with_problem(LIVE, ""))
        self.assertEqual(harness.resolved, ["network_problem"])
        self.assertEqual(harness.notes[-1].kind, "network_ok")

    def test_a_world_that_needs_attention_or_crashed_resolves_when_it_is_fine_again(self):
        harness = Harness(LIVE)
        harness.show(replace(LIVE, phase=Phase.ATTENTION))
        harness.show(LIVE)
        self.assertIn("attention", harness.resolved)
        harness = Harness(LIVE)
        harness.show(STOPPED)
        harness.show(LIVE)
        self.assertIn("crashed", harness.resolved)

    def test_server_files_resolve_once_they_are_ready(self):
        harness = Harness()
        harness.ctx.preparation = harness.prep
        harness.prep.ready = True
        harness.notifier.check_preparation()
        self.assertEqual(harness.resolved, [], "nothing was said, nothing to resolve")
        harness.prep.ready, harness.prep.failed, harness.notifier.preparing = False, True, True
        harness.notifier.check_preparation()
        harness.prep.ready, harness.prep.failed = True, False
        harness.notifier.check_preparation()
        self.assertEqual(harness.resolved, ["files_failed"])


class BellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_bell_marks_resolved_notices_and_drops_their_button(self):
        from sharever_connect.overlays import NoteRow
        from sharever_connect.window import MainWindow
        notes = []
        fake = SimpleNamespace(notes=notes, update_bell=lambda: None, notes_panel=None)
        MainWindow.remember_note(fake, "Sharever Network needs attention", PROBLEMS["unauthorized"], "warning",
                                 ("Sign in", lambda: None), "network_problem")
        MainWindow.remember_note(fake, "Saved", "", "success")
        MainWindow.resolve_notes(fake, "network_problem", PROBLEMS["offline"])
        self.assertFalse(notes[1][6], "a different problem's notice stays")
        MainWindow.resolve_notes(fake, "network_problem", PROBLEMS["unauthorized"])
        self.assertTrue(notes[1][6])
        self.assertIsNone(notes[1][4])
        panel = SimpleNamespace(close_menu=lambda: None)
        row = NoteRow(notes[1], False, panel)
        from PySide6.QtWidgets import QLabel, QPushButton
        self.assertEqual(row.findChildren(QPushButton), [])
        self.assertTrue(any(text.text().startswith("Resolved") for text in row.findChildren(QLabel)))
        self.assertFalse(NoteRow(notes[0], False, panel).resolved)


if __name__ == "__main__":
    unittest.main()
