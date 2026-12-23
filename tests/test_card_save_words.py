"""The Worlds card's save line in short, plain words: where the latest save is (the owner, build12)."""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from sharever_connect.crew_hosting import CrewHosting

NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc).timestamp()
FIVE_DAYS = "2026-12-11T12:00:00Z"
TODAY = "2026-12-16T11:57:00Z"
W = "0b6f1c1e-1111-4222-8333-944455556666"


def crew(copy=None, known=None, hosts=False, latest=None, has=False, final=False):
    sender = SimpleNamespace(latest={W: latest} if latest else {}, final_pending=lambda world_id: final)
    return SimpleNamespace(available=True, waiting={}, pulling=None, known={W: known} if known else {},
                           copy_for=lambda world_id: copy, hosts=lambda world_id: hosts, sender=sender,
                           has_save=lambda world_id, sha: has, status=lambda world_id, now=None: "long status")


def words(fake, running_on=None):
    return CrewHosting.card_status(fake, W, NOW, running_on)


class CardSaveWordsTests(unittest.TestCase):
    def test_this_pc_has_the_latest_save(self):
        self.assertEqual(words(crew(known={"latest": {"savedAt": TODAY, "sha256": "a"}}, has=True)),
                         "Latest save is on this PC · 3 min ago")
        self.assertEqual(words(crew(hosts=True, latest={"savedAt": FIVE_DAYS})),
                         "Latest save is on this PC · 5 days ago")

    def test_a_newer_save_is_on_another_pc(self):
        known = {"latest": {"savedAt": TODAY, "sha256": "b"}, "host": "Anna"}
        self.assertEqual(words(crew(copy={"savedAt": FIVE_DAYS}, known=known)),
                         "Saved here 5 days ago · newer save on Anna’s PC")
        self.assertEqual(words(crew(known=known)), "Latest save is on Anna’s PC")

    def test_running_elsewhere_the_newest_save_is_there(self):
        self.assertEqual(words(crew(copy={"savedAt": FIVE_DAYS}), running_on="Anna"),
                         "Saved here 5 days ago · newer save on Anna’s PC")
        self.assertEqual(words(crew(hosts=True), running_on="Anna"), "Latest save is on Anna’s PC")

    def test_no_copy_and_no_save(self):
        self.assertEqual(words(crew()), "No copy on this PC yet")
        self.assertEqual(words(crew(known={"latest": None})), "Not saved yet")
        self.assertEqual(words(crew(hosts=True)), "Not saved yet")
        self.assertEqual(words(crew(hosts=True, final=True)), "Saving the final copy…")

    def test_every_line_is_short_and_opens_nothing(self):
        known = {"latest": {"savedAt": TODAY, "sha256": "b"}, "host": "Anna"}
        for text in (words(crew(copy={"savedAt": FIVE_DAYS}, known=known)), words(crew(known=known)),
                     words(crew())):
            self.assertLessEqual(len(text), 60, text)
            self.assertNotIn("›", text)
            self.assertNotIn("Send save to", text)


if __name__ == "__main__":
    unittest.main()
