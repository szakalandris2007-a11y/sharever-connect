"""The start card on Worlds: which step a start is on, and what it says. Runs offscreen."""

import unittest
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
        self.assertEqual(current_step(ctx(phase="RUNNING"))[0], ANSWER)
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
        self.assertEqual([state.text() for state in steps.states], ["Done", "Now", "", "", "", ""])
        self.assertEqual([dot.tone for dot in steps.dots][:3], ["success", "warning", "neutral"])
        self.assertEqual(steps.bar.value(), 500)
        self.assertEqual(len(steps.names), len(STEPS))
        steps.set("", None)
        self.assertTrue(steps.widget.isHidden())



class CrewLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_says_where_the_latest_save_is_with_a_hint(self):
        from sharever_connect.views.worlds import CREW_TIP, crew_line

        def texts(layout):
            return [layout.itemAt(i).widget() for i in range(layout.count()) if layout.itemAt(i).widget()]
        crew = SimpleNamespace(available=True, status=lambda world_id: "Your copy is from 11:02")
        first, mark = texts(crew_line(SimpleNamespace(crew=crew), "W"))
        self.assertEqual(first.text(), "✓ Your copy is from 11:02")
        self.assertEqual(mark.tip_text, CREW_TIP)
        crew.status = lambda world_id: "No copy on this PC yet"
        self.assertEqual(texts(crew_line(SimpleNamespace(crew=crew), "W"))[0].text(), "No copy on this PC yet")
        self.assertIsNone(crew_line(SimpleNamespace(crew=None), "W"))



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
