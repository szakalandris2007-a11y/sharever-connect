"""The start card on Worlds: which step a start is on, and what it says. Runs offscreen."""

import unittest

from sharever_connect.ark_hosting import RCON_WAIT
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from sharever_connect.server_preparation import Progress
from sharever_connect.views.start_steps import (ANSWER, ASKING, FILES, MODS, SERVER, SETTINGS, STEPS, StartSteps,
                                                current_step)


def ctx(phase="STOPPED", kind=None, progress=None, busy=False):
    hosting = SimpleNamespace(evidence=SimpleNamespace(phase=SimpleNamespace(name=phase)), web_kind=kind,
                              web_progress=progress)
    return SimpleNamespace(hosting=hosting, preparation=SimpleNamespace(busy=busy))


class StepTests(unittest.TestCase):
    def test_each_command_and_phase_maps_to_its_step(self):
        self.assertIsNone(current_step(ctx()))
        self.assertEqual(current_step(ctx(), requested=True), (FILES, ASKING, None, None))   # right after Start
        self.assertEqual(current_step(ctx(kind="world.prepare", progress=Progress("Checking the server files")))[0],
                         FILES)
        mods = current_step(ctx(kind="world.prepare", progress=Progress("Mod 2 of 5: Checking for updates",
                                                                         detail="123")))
        self.assertEqual(mods, (MODS, "Mod 2 of 5: Checking for updates · 123", None, None))
        self.assertEqual(current_step(ctx(kind="world.applyConfig"))[0], SETTINGS)
        self.assertEqual(current_step(ctx(kind="world.start"))[0], SERVER)
        self.assertEqual(current_step(ctx(phase="STARTING"))[0], SERVER)
        # ARK runs but still loads the world: still that step; the next one only once it answers (0.4.8).
        self.assertEqual(current_step(ctx(phase="RUNNING"))[0], SERVER)
        answering = ctx(phase="RUNNING")
        answering.hosting.evidence.message = RCON_WAIT
        self.assertEqual(current_step(answering)[0], ANSWER)
        self.assertIsNone(current_step(ctx(phase="READY")))
        self.assertEqual(current_step(ctx(busy=True), requested=True)[0], FILES)


class CardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_done_now_and_next_with_a_hint_for_every_step(self):
        steps = StartSteps()
        steps.set("Starting Ragnarok", (MODS, "Mod 1 of 2: Up to date", 1, 2))
        self.assertFalse(steps.widget.isHidden())
        self.assertEqual([state.text() for state in steps.states], ["Done", "In progress", "", "", "", ""])
        self.assertEqual([place.tone for place in steps.states][:3], ["success", "warning", "neutral"])
        self.assertEqual((steps.now_name.text(), steps.now_name.mark.tip_text), STEPS[MODS])
        self.assertEqual(steps.track.accessibleName(), "Files: Done, Mods: In progress")
        self.assertEqual(steps.bar.value(), 500)
        self.assertEqual(len(steps.states), len(STEPS))
        steps.fail("Starting Ragnarok didn’t finish", MODS, "Steam didn’t answer.", None, None)
        self.assertEqual([place.tone for place in steps.states][:3], ["success", "error", "neutral"])
        self.assertTrue(steps.now.isHidden(), "nothing is under way")
        steps.set("", None)
        self.assertTrue(steps.widget.isHidden())

    def test_learns_how_long_each_step_takes_on_this_pc(self):
        import shutil, tempfile
        from pathlib import Path
        from sharever_connect.views.start_steps import TOTAL_TEXT, StepHistory
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        history = StepHistory(folder / "start-steps.json")
        steps = StartSteps(history)
        self.assertEqual(steps.expect.text(), TOTAL_TEXT)
        steps.set("Starting", (FILES, ASKING, None, None), now=0)
        steps.set("Starting", (MODS, "", None, None), now=30)
        steps.set("Starting", (SETTINGS, "", None, None), now=330)
        steps.set("Starting", (SERVER, "", None, None), now=335)
        steps.set("Starting", (ANSWER, "", None, None), now=935)
        steps.set("", None, now=995)
        self.assertEqual([history.expected(step) for step in (FILES, MODS, SETTINGS, SERVER, ANSWER)],
                         [30, 300, 5, 600, 60])
        again = StartSteps(history)
        again.set("Starting", (FILES, ASKING, None, None), now=0)
        self.assertIn("about 17 min", again.expect.text())
        self.assertIn("On this PC it took about 10 min lately.", again.tips[SERVER])

    def test_a_start_seen_from_the_middle_doesnt_count_its_first_step(self):
        from sharever_connect.views.start_steps import StepHistory
        history = StepHistory(None)
        recorded = []
        history.record = lambda step, seconds: recorded.append((step, seconds))
        steps = StartSteps(history)
        steps.set("Starting", (SERVER, "", None, None), now=0)
        steps.set("Starting", (ANSWER, "", None, None), now=100)
        self.assertEqual(recorded, [])



class CrewLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_says_where_the_latest_save_is_in_plain_words(self):
        from sharever_connect.views.worlds import crew_words
        crew = SimpleNamespace(available=True, status=lambda world_id: "Your copy is from 11:02")
        self.assertEqual(crew_words(SimpleNamespace(crew=crew), "W"), "Your copy is from 11:02")
        crew.status = lambda world_id: "No copy on this PC yet"
        self.assertEqual(crew_words(SimpleNamespace(crew=crew), "W"), "No copy on this PC yet")
        self.assertEqual(crew_words(SimpleNamespace(crew=None), "W"), "")



class LiveLineTests(unittest.TestCase):
    def test_says_joinable_only_once_friends_can_join(self):
        from sharever_connect.views.state import LIVE_WAITING, OFFLINE_LIVE, live_line
        world = SimpleNamespace(role="host", backend_error="not_running")
        ctx = SimpleNamespace(social=None, hosting=SimpleNamespace(
            evidence=SimpleNamespace(network=SimpleNamespace(worlds=(world,)))))
        self.assertEqual(live_line(ctx), LIVE_WAITING)
        world.backend_error = None
        self.assertEqual(live_line(ctx), "Friends can join.")
        ctx.social = SimpleNamespace(available=True, requests=True, session=SimpleNamespace(appear_offline=True))
        self.assertEqual(live_line(ctx), OFFLINE_LIVE)


if __name__ == "__main__":
    unittest.main()
