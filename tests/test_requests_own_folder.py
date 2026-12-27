"""Requests for a world that is on this PC go to the world's own server folder, whichever one Settings names now.

Settings, Server storage, Move…, "Switch" leaves the worlds where they are ("Nothing moves"), also while one runs.
Until 0.5.7 every request for such a world that wasn't a start (the player list, a kick or ban, a message, the list of
who can kick and ban) was refused with "This PC doesn’t have this world yet. Start the world to set it up here.",
while the world ran on that very PC.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sharever_connect.command_execution import Execution, Lease, parse_payload
from tests.test_admin import ALICE, FakeHost, claim

NOT_HERE = "This PC doesn’t have this world yet. Start the world to set it up here."


class OwnFolderTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.world_folder, self.chosen = self.root / "c" / "Servers", self.root / "d" / "Servers"
        self.lease = Lease()
        self.lease.renew(float("inf"))
        self.locked = []
        self.enterContext(patch("sharever_connect.command_execution.install_lock",
                                side_effect=lambda folder: self.locked.append(folder)
                                or __import__("contextlib").nullcontext()))

    def run_command(self, host, kind, **payload):
        item = claim(kind, **payload)
        return Execution(host, self.chosen).perform(item, parse_payload(item), self.lease)

    def test_a_running_world_answers_after_another_folder_was_chosen(self):
        host = FakeHost(self.world_folder, online=[ALICE])
        outcome = self.run_command(host, "world.players")
        self.assertNotEqual(outcome.detail, NOT_HERE)
        self.assertEqual(outcome.state, "succeeded")
        self.assertEqual(self.run_command(host, "world.kick", steamId=ALICE).detail, "Player kicked.")
        self.assertEqual(self.run_command(host, "world.broadcast", message="Hello").state, "succeeded")

    def test_the_admin_list_is_saved_in_the_worlds_own_folder(self):
        host = FakeHost(self.world_folder, running=False)
        host.path = self.root / "state" / "worlds.json"
        with patch("sharever_connect.admin_sources.take") as take, \
                patch("sharever_connect.admin_sources.is_owner", return_value=False):
            outcome = self.run_command(host, "world.admins", steamIds=[ALICE])
        self.assertEqual(outcome.state, "succeeded", outcome.detail)
        self.assertEqual(self.locked, [self.world_folder])
        take.assert_called_once()

    def test_a_world_that_is_not_here_is_still_refused(self):
        host = FakeHost(self.world_folder)
        host.worlds.clear()
        self.assertEqual(self.run_command(host, "world.players").detail, NOT_HERE)

    def test_a_start_keeps_the_folder_it_was_given(self):
        from types import SimpleNamespace
        execution = Execution(FakeHost(self.world_folder), self.chosen)
        execution._in_its_own_folder(SimpleNamespace(kind="world.start", scope=claim("world.start").scope))
        self.assertEqual(execution.root, self.chosen)


if __name__ == "__main__":
    unittest.main()
