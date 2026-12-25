"""0.4.6: while one PC starts a world, every other PC sees it within seconds and has no Start (contract 2.11),
and a 2.10 site's "another PC is starting it" refusal shows the same."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect.social import SocialError
from sharever_connect.social_qt import start_code
from sharever_connect.views.web_worlds import WebWorlds, effective, elsewhere_text, status_text, step_text

ME, OTHER = "dev-me", "dev-laptop"


def listed(**fields):
    return {"worldId": "W1", "name": "Crew Island", "status": "stopped", "role": "owner", "hostDeviceId": OTHER,
            "hostName": "Anna", **fields}


class StepTests(unittest.TestCase):
    def test_step_words(self):
        self.assertEqual(step_text("claim"), "Getting ready")
        self.assertEqual(step_text("world.prepare"), "Preparing files and mods")
        self.assertEqual(step_text("world.applyConfig"), "Applying settings")
        self.assertEqual(step_text("world.start"), "Starting the server")
        self.assertEqual(step_text("world.somethingNew"), "")
        self.assertEqual(step_text(None), "")

    def test_effective_status_and_who_starts_it(self):
        world = effective(listed(effectiveStatus="starting", startingOn={"deviceId": OTHER, "name": "Anna"},
                                 step="world.prepare", since="2026-12-08T20:00:00Z"), ME)
        self.assertEqual((world["status"], world["siteStatus"]), ("starting", "stopped"))
        self.assertFalse(world["startingHere"])
        self.assertEqual(status_text(world), "Starting on Anna’s PC · Preparing files and mods")
        self.assertIn("Anna is starting it on their PC right now (preparing files and mods)", elsewhere_text(world))

    def test_a_start_on_this_pc_is_not_elsewhere(self):
        world = effective(listed(effectiveStatus="starting", startingOn={"deviceId": ME, "name": "Me"}, step="claim"),
                          ME)
        self.assertTrue(world["startingHere"])
        self.assertEqual(status_text(world), "Starting on this PC · Getting ready")
        self.assertEqual(elsewhere_text(world), "")

    def test_a_crew_pc_claiming_from_this_host_is_elsewhere(self):
        world = effective(listed(hostDeviceId=ME, hostIsThisDevice=True, effectiveStatus="starting",
                                 startingOn={"deviceId": OTHER, "name": "Anna"}, step="claim"), ME)
        self.assertFalse(world["startingHere"])
        self.assertIn("Anna is starting it", elsewhere_text(world))

    def test_a_210_site_is_shown_as_it_says(self):
        world = effective(listed(), ME)
        self.assertEqual(world["status"], "stopped")
        self.assertNotIn("siteStatus", world)
        self.assertEqual(effective(listed(status="running", effectiveStatus="running"), ME)["status"], "running")

    def test_conflict_reasons(self):
        self.assertEqual(start_code(SocialError("conflict", reason="busy")), "starting_elsewhere")
        self.assertEqual(start_code(SocialError("conflict", reason="active")), "running_elsewhere")
        self.assertEqual(start_code(SocialError("conflict")), "conflict")
        self.assertEqual(start_code(SocialError("forbidden")), "forbidden")


class ListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.toasts, self.replies = [], []
        test = self

        class Social:
            available = parity = True

            def call(self, path, body, callback, action):
                callback({"snapshots": []} if path == "worlds/snapshots" else {"worlds": test.replies.pop(0)}, None, None)
                return True

        def start_here(world_id, callback, **_how):
            callback(None, "This world is starting or stopping right now. Try again in a moment.", "starting_elsewhere")
            return True

        self.ctx = SimpleNamespace(social=Social(), hosting=None, preparation=None,
                                   crew=SimpleNamespace(available=True, starting=None, start_here=start_here,
                                                        copy_for=lambda world_id: {"sha256": "a" * 64}),
                                   device=SimpleNamespace(command_identity=ME),
                                   toast=lambda *args: self.toasts.append(args))
        self.web = WebWorlds(self.ctx, self.host)

    def test_start_is_off_while_another_pc_starts_it(self):
        self.replies.append([listed(effectiveStatus="starting", startingOn={"deviceId": OTHER, "name": "Anna"},
                                    step="world.start")])
        self.web.load()
        action = self.web.play_button(self.web.worlds[0])
        self.assertEqual(action.text(), "Starting…")
        self.assertFalse(action.isEnabled())
        self.assertIn("Anna is starting it", action.toolTip())

    def test_this_pcs_own_start_shows_starting(self):
        self.replies.append([listed(effectiveStatus="starting", startingOn={"deviceId": ME, "name": "Me"},
                                    step="claim")])
        self.web.load()
        action = self.web.play_button(self.web.worlds[0])
        self.assertEqual(action.text(), "Starting…")
        self.assertFalse(action.isEnabled())

    def test_a_busy_refusal_on_a_210_site_holds_start_off(self):
        self.replies.append([listed()])
        self.web.load()
        self.replies.append([listed()])    # the 2.10 list, loaded again after the refusal, still says stopped
        with patch("sharever_connect.views.web_worlds.host_blocked_reason", return_value=""):   # this PC can host
            self.web.start(self.web.worlds[0])
        self.assertEqual(self.web.blocked["title"], "Anna’s PC is starting Crew Island")   # one card, no toast
        self.assertEqual(self.toasts, [])
        world = self.web.worlds[0]
        self.assertEqual(world["status"], "starting")
        self.assertFalse(self.web.play_button(world).isEnabled())
        self.assertEqual(status_text(world), "Starting on Anna’s PC")
        self.web.held["w1"] = ("Anna", 0)  # the hold ran out
        self.replies.append([listed()])
        self.web.load()
        self.assertEqual(self.web.worlds[0]["status"], "stopped")


if __name__ == "__main__":
    unittest.main()
