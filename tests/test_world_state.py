"""Worlds plan step 1: the nine states, one main button each (boards 12-20), and the ⋯ menu (board 22)."""
import unittest
from sharever_connect import world_state

from sharever_connect.world_state import (ATTENTION, NO_HOST, NOT_READY, NOT_RUNNING, READY, RUNNING_ELSEWHERE,
                                          RUNNING_HERE, STARTING, STATES, STOPPING, WAITING, Facts, header,
                                          right_now, state_of)


def made(**values):
    return Facts(**values)


class StateTests(unittest.TestCase):
    def test_every_server_status_becomes_one_of_the_nine(self):
        cases = {
            "draft": NO_HOST, "not_started": READY, "stopped": READY, "preparing": STARTING, "starting": STARTING,
            "stopping": STOPPING, "host_offline": ATTENTION, "needs_attention": ATTENTION, "error": ATTENTION,
            "outcome_unknown": ATTENTION, "stuck": ATTENTION,
        }
        for status, state in cases.items():
            self.assertEqual(state_of(made(status=status, save_on="here")), state, status)
        self.assertEqual(state_of(made(status="running", host_here=True)), RUNNING_HERE)
        self.assertEqual(state_of(made(status="running", host="Bence")), RUNNING_ELSEWHERE)

    def test_the_boards_words_and_buttons(self):
        boards = [
            (made(status="draft"), "No host PC yet", "Host on this PC",
             "Host it here and it runs on this PC."),
            (made(status="not_started", files_ready=False, download="18.4 GB to download, about 12 minutes"),
             "Not ready on this PC yet", "Get this PC ready",
             "The game server files aren’t on this PC yet. 18.4 GB to download, about 12 minutes."),
            (made(status="stopped", save_on="here"), "Ready", "Start",
             "Newest save on this PC"),
            (made(status="starting", host="Bence", step=2), "Starting", "Cancel", "On Bence’s PC · Getting the newest save"),
            (made(status="running", host_here=True, playing=2, running_for="1 h 12 min",
                  last_saved="4 minutes ago"), "Running", "Save and stop",
             "On this PC · 2 playing · running for 1 h 12 min · last saved 4 minutes ago"),
            (made(status="running", host="Bence", playing=1, running_for="25 minutes"), "Running",
             "Join", "On Bence’s PC · 1 playing · running for 25 minutes"),
            (made(status="stopping", host_here=True), "Saving and stopping", "", ""),
            (made(status="stopping", host="Bence"), "Saving and stopping", "",
             "On Bence’s PC"),
            (made(status="needs_attention", save_on="here"), "Needs attention", "Check and repair",
             "Connect couldn’t check the server. Your world files are safe and can be recovered."),
        ]
        for facts, label, button, line in boards:
            top = header(facts)
            self.assertEqual((top.label, top.button), (label, button), facts.status)
            if line:
                self.assertEqual(top.line, line, facts.status)

    def test_waiting_for_the_newest_save_never_starts_from_an_older_one(self):
        top = header(made(status="stopped", save_on="other", save_pc="Bence", save_pc_on=False))
        self.assertEqual((top.state, top.label, top.button), (WAITING, "Waiting for save", ""))
        self.assertEqual(top.waiting, "You can start it as soon as Bence’s PC is on.")
        self.assertIn("never starts from an older save", top.line)

    def test_a_friends_world_you_cant_start_has_no_button_and_says_whom_you_wait_for(self):
        top = header(made(status="stopped", mine=False, role="player", owner="Bence", can_start_here=False))
        self.assertEqual((top.state, top.label, top.button), (NOT_RUNNING, "Not running", ""))
        self.assertEqual(top.line, "Only Bence’s PCs can start this world. You can join as soon as it runs.")
        self.assertEqual(top.waiting, "Waiting for Bence to start it.")

    def test_at_most_one_main_button_in_every_state(self):
        for state in STATES:
            self.assertNotIn(",", header(made(status={"no_host": "draft"}.get(state, "stopped"))).button)

    def test_ready_needs_the_files_first(self):
        self.assertEqual(state_of(made(status="stopped", save_on="here", files_ready=False)), NOT_READY)


class RightNowTests(unittest.TestCase):
    def test_join_is_only_promised_while_it_can_be_pressed(self):
        there = Facts(status="running", host="ALEX-PC")
        self.assertEqual(right_now(there), ("Running on ALEX-PC", "Join and ARK opens by itself."))
        self.assertEqual(right_now(there, joinable=False), ("Running on ALEX-PC", ""))
        self.assertEqual(right_now(there, "14:02", joinable=False)[1], "Since 14:02.")


class MenuTests(unittest.TestCase):
    def words(self, facts):
        return [(item.text, item.enabled, item.why) for item in header(facts).menu]

    def test_your_world_not_running_and_running(self):
        self.assertEqual(self.words(made(status="stopped", save_on="here")),
                         [("Rename", True, ""), ("Send save to…", True, ""), ("Delete world…", True, "")])
        self.assertEqual(self.words(made(status="running", host_here=True, save_on="here")),
                         [("Rename", True, ""), ("Send save to…", False, ""),
                          ("Delete world…", False, "Stop the world first.")])

    def test_the_save_elsewhere_brings_it_here_instead_of_sending(self):
        items = self.words(made(status="stopped", save_on="other", save_pc="Bence", save_pc_on=True))
        self.assertIn(("Bring the save to this PC", True, ""), items)
        self.assertNotIn("Send save to…", [text for text, _, _ in items])

    def test_a_friends_world_and_a_crew_world(self):
        self.assertEqual(self.words(made(mine=False, role="player")), [("Leave world", True, "")])
        crew = self.words(made(mine=False, role="player", crew="Friday crew"))
        self.assertEqual(crew[0], ("Leave crew…", True, ""))
        self.assertEqual(crew[1][0], "Open Friday crew")

    def test_delete_is_marked_as_danger(self):
        self.assertTrue(header(made(status="stopped")).menu[-1].danger)


class IconTests(unittest.TestCase):
    def test_every_button_and_menu_icon_is_one_connect_draws(self):
        from sharever_connect.components import ICON_PATHS
        from sharever_connect.theme import FILLED, GLYPHS
        known = set(ICON_PATHS) | set(GLYPHS) | set(FILLED)
        names = {icon for _words, icon in world_state.BUTTONS.values() if icon}
        for facts in (world_state.Facts(), world_state.Facts(mine=False), world_state.Facts(mine=False, crew="C"),
                      world_state.Facts(save_on="other"), world_state.Facts(save_on="here")):
            names |= {item.icon for item in world_state.menu(facts)}
        self.assertEqual(sorted(names - known), [])


if __name__ == "__main__":
    unittest.main()
