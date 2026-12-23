"""A hosted world is private to Sharever Network: the Diagnostics check that says so."""

import unittest
from types import SimpleNamespace

from sharever_connect.views.diagnostics import PRIVATE_BAD, PRIVATE_OK, PRIVATE_UNKNOWN, privacy_check


def ctx(run, ok):
    return SimpleNamespace(hosting=SimpleNamespace(engine=SimpleNamespace(run=run, protection_ok=ok)))


class PrivacyCheckTests(unittest.TestCase):
    def test_says_what_it_knows(self):
        self.assertEqual(privacy_check(ctx(None, False)), ("Private world", PRIVATE_UNKNOWN, "neutral"))
        self.assertEqual(privacy_check(ctx(object(), True)), ("Private world", PRIVATE_OK, "success"))
        self.assertEqual(privacy_check(ctx(object(), False)), ("Private world", PRIVATE_BAD, "warning"))
        self.assertIsNone(privacy_check(SimpleNamespace(hosting=None)))

    def test_no_advice_to_restart_while_no_world_runs(self):
        """22 Dec: Hosting said "No world running" and Private world said "Stop the world and start it again"."""
        stopped = ctx(object(), False)
        stopped.view = SimpleNamespace(running=False)
        self.assertEqual(privacy_check(stopped), ("Private world", PRIVATE_UNKNOWN, "neutral"))
        stopped.view.running = True
        self.assertEqual(privacy_check(stopped), ("Private world", PRIVATE_BAD, "warning"))


if __name__ == "__main__":
    unittest.main()
