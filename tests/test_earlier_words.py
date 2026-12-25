"""Words an older Connect left behind are still known after the texts were shortened (0.5.6).

The note of the last start is kept in this PC's record, and sharever.app keeps a world's last start until its next
one. Both outlive an update, and a friend's PC may still run the Connect before it. 25 Dec review: a start that was
cancelled before the update opened as "Needs attention" after it."""

import tempfile
import unittest
from pathlib import Path

from sharever_connect.ark_hosting import ArkHosting, Phase, passing_note
from sharever_connect.command_execution import USER_STOPPED, USER_STOPPED_EARLIER
from sharever_connect.views.start_steps import UNCHANGED, cancelled_words
from sharever_connect.views.web_worlds import effective, says_cancelled

# As Connect said them up to 0.5.5 and in the first builds of 0.5.6.
STOPPED_055 = "You stopped this start. The world never finished loading, so its last save is exactly as it was."
STALLED_055 = ("ARK stopped making progress loading your world for 15 minutes, so Connect ended this start. Nobody "
               "played and nothing was saved: your world’s last save is exactly as it was. Try again. If it happens "
               "again, open the server log.")
CANCELLED_055 = "The start was stopped on the host PC. The world’s last save wasn’t changed. Start it again any time."


class RecordOfAnOlderConnect(unittest.TestCase):
    def test_its_notes_about_a_start_that_is_gone_are_passing_ones(self):
        for note in (STOPPED_055, STALLED_055, STALLED_055 + " ARK had a window open that may have been waiting"):
            with self.subTest(note[:40]):
                self.assertTrue(passing_note(note))
        self.assertFalse(passing_note("Windows Firewall settings for this world changed, so Connect stopped it."))
        self.assertFalse(passing_note("You stopped"))

    def test_a_start_cancelled_before_the_update_opens_as_stopped_with_nothing_to_look_at(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for note in (STOPPED_055, STALLED_055):
            with self.subTest(note[:40]):
                ArkHosting(root / "host.json", lambda evidence: None)._write(run=None, last=note)
                seen = []
                host = ArkHosting(root / "host.json", seen.append)
                host.restore()
                self.assertEqual(host.last, "")
                self.assertIs(seen[-1].phase, Phase.STOPPED)
                self.assertFalse(seen[-1].message)


class SiteWordsOfAnOlderConnect(unittest.TestCase):
    def test_the_earlier_sentence_is_the_one_older_builds_sent(self):
        self.assertIn(CANCELLED_055, USER_STOPPED_EARLIER)
        self.assertNotIn(USER_STOPPED, USER_STOPPED_EARLIER)

    def test_a_cancelled_start_is_known_by_either_sentence(self):
        for words in (USER_STOPPED, CANCELLED_055):
            with self.subTest(words[:50]):
                self.assertTrue(says_cancelled(words))
                self.assertEqual(cancelled_words(words), UNCHANGED)
        self.assertFalse(says_cancelled("Sharever gave the world to another PC."))
        self.assertEqual(cancelled_words("The start was stopped."), "")

    def test_a_world_cancelled_by_an_older_connect_is_just_stopped(self):
        for site in ({"statusNote": CANCELLED_055}, {"lastStartFailure": {"reason": CANCELLED_055, "name": "Laptop",
                                                                          "step": "loading_world"}}):
            with self.subTest(sorted(site)):
                shown = effective({"worldId": "w1", "name": "Tiny", "status": "error", "hostDeviceId": "pc-9", **site}, "me")
                self.assertEqual(shown["status"], "stopped")
                self.assertFalse(shown.get("statusNote"))
                self.assertIsNone(shown.get("lastStartFailure"))


if __name__ == "__main__":
    unittest.main()
