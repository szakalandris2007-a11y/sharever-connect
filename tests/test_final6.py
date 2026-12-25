"""0.4.8 field reports fixed in final6: a crew save that "waited for a visit" that wasn't there, mods
offered again though they were here, the start card, the Worlds filter and a resumed server download."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect import crew_hosting
from sharever_connect.crew_hosting import Busy, busy_text, offline_text, waiting_text
from sharever_connect.server_preparation import CHECKING_EXISTING, has_partial_download
from sharever_connect.views.worlds import failure_resolved, world_group


class SaveWaitWordsTests(unittest.TestCase):
    def crew(self, online):
        crew = crew_hosting.CrewHosting.__new__(crew_hosting.CrewHosting)
        crew.known = {"w": {"latest": None, "host": "Anna", "saved": True, "online": online, "checked": 0}}
        crew.now = lambda: 10
        return crew

    def test_isnt_online_only_when_the_site_says_so(self):
        from sharever_connect.crew_hosting import NotOffered, NotReachable, ask_send_text, connecting_text
        # final8 two-PC test: "isn't online" only when sharever.app doesn't show it AND it didn't answer.
        self.assertEqual(self.crew(False).no_peer_text("w", "Anna", NotOffered()), offline_text("Anna"))
        self.assertEqual(self.crew(False).no_peer_text("w", "Anna", NotReachable()), offline_text("Anna"))
        self.assertNotIn("isn’t online", self.crew(False).no_peer_text("w", "Anna"))
        # final8: unknown is never "isn't online" (the 0.4.8 laptop said so 5–20 ms after netd started).
        self.assertEqual(self.crew(None).no_peer_text("w", "Anna"), connecting_text("Anna"))
        self.assertEqual(self.crew(None).no_peer_text("w", "Anna", NotOffered()), connecting_text("Anna"))
        self.assertEqual(self.crew(True).no_peer_text("w", "Anna", NotReachable()), connecting_text("Anna"))
        online = self.crew(True).no_peer_text("w", "Anna", NotOffered())
        self.assertEqual(online, ask_send_text("Anna"))
        self.assertIn("Ask them to send it", online)
        self.assertEqual(self.crew(True).no_peer_text("w", "Anna"), waiting_text("Anna"))
        for online in (None, True):
            for failure in (None, NotOffered(), NotReachable()):
                self.assertNotIn("isn’t online", self.crew(online).no_peer_text("w", "Anna", failure))

    def test_a_busy_pc_says_what_it_waits_for(self):
        self.assertEqual(self.crew(False).no_peer_text("w", "Anna", Busy(False)), busy_text(False))
        self.assertIn("visiting", busy_text(True))
        self.assertNotIn("visiting", busy_text(False))


class GroupTests(unittest.TestCase):
    def test_each_world_has_one_group(self):
        self.assertEqual(world_group(None), "yours")
        self.assertEqual(world_group({"role": "owner", "privacy": "crew"}), "yours")
        self.assertEqual(world_group({"role": "member", "privacy": "crew"}), "crew")
        self.assertEqual(world_group({"role": "player", "crewId": "c1"}), "crew")
        self.assertEqual(world_group({"role": "player", "privacy": "invite"}), "friends")


class FailureCardTests(unittest.TestCase):
    def test_the_card_goes_once_the_world_runs_or_is_gone(self):
        world = {"worldId": "W1", "status": "draft"}
        failure = {"world": world}
        self.assertFalse(failure_resolved(failure, [world]))
        self.assertTrue(failure_resolved(failure, [{"worldId": "w1", "status": "running"}]))
        self.assertTrue(failure_resolved(failure, [{"worldId": "other", "status": "stopped"}]))
        self.assertFalse(failure_resolved(failure, []))   # no list yet: nothing to decide


class ResumeTests(unittest.TestCase):
    def test_files_from_an_earlier_try_are_checked_first(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(has_partial_download(folder))
            os.makedirs(Path(folder) / "steamapps" / "downloading" / "376030")
            self.assertTrue(has_partial_download(folder))
        self.assertEqual(CHECKING_EXISTING, "Checking files already downloaded")


if __name__ == "__main__":
    unittest.main()
