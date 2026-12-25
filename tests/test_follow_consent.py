"""0.5.0 security: a followed list's new revision at Start. Additions go in as before; a revision that removes mods
asks the owner first (names, the download, mods whose items live in their own save), and the step always ends,
whatever goes wrong: an odd answer or no answer at all never leaves the world "Starting…"."""

import time
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from sharever_connect.views import mods_dialogs
from sharever_connect.views import mods_follow as follow_view
from tests import test_mods_follow   # by its module: a test class imported by name runs again here
from tests.test_mods_page import ETERNAL, PRIMAL, S_PLUS, WORLD

APP = QApplication.instance() or QApplication([])


class FollowConsent(test_mods_follow.FollowAtStart):
    locals().update({name: None for name in dir(test_mods_follow.FollowAtStart) if name.startswith("test_")})

    def setUp(self):
        super().setUp()
        self.asked = []
        self.answer = True

        def confirm(step, found, added, removed, lost):
            self.asked.append((step.removal_words(found, added, removed, lost), added, removed, lost))
            return self.answer

        patcher = mock.patch.object(follow_view.BeforeStart, "confirm_removal", confirm)
        patcher.start()
        self.addCleanup(patcher.stop)

    def revision(self, mods):
        item = self.server.lists[self.list_id]
        item["revision"] += 1
        item["mods"] = [entry.to_json() for entry in mods]
        item["history"][item["revision"]] = {"description": "", "mods": item["mods"], "settings": None}

    def test_additions_only_go_in_without_asking(self):
        self.link()
        self.revision([S_PLUS, PRIMAL])
        took, done = self.run_step()
        self.assertEqual((took, done, self.asked), (True, [1], []))
        self.assertEqual([path for path, _ in self.social.calls], ["worlds/get", "worlds/update"])

    def test_a_revision_that_removes_a_mod_asks_and_start_without_it_changes_nothing(self):
        self.link()
        self.revision([PRIMAL, ETERNAL])
        self.answer = False
        took, done = self.run_step()
        self.assertEqual(done, [1], "the world starts")
        self.assertEqual([path for path, _ in self.social.calls], ["worlds/get"], "nothing written")
        self.assertEqual(self.social.mods, [S_PLUS.to_json()])
        self.assertEqual(self.server.worlds[WORLD]["modlistRevision"], 1, "the link stays")
        (title, words, warning), added, removed, lost = self.asked[0]
        self.assertEqual(title, "Pack: the new version removes mods")
        self.assertIn(f"Removed: {S_PLUS.label}.", words)
        self.assertIn(f"Added: {PRIMAL.label}, {ETERNAL.label}.", words)
        self.assertIn("Download size not known yet.", words)
        self.assertIn("older version of this list", words)
        self.assertNotRegex(f"{title} {words}", r"(?i)revision|\d")
        self.assertEqual(warning, "")

    def test_use_revision_puts_it_in(self):
        self.link()
        self.revision([PRIMAL])
        took, done = self.run_step()
        self.assertEqual(done, [1])
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.social.calls[-1][1]["mods"], [{"id": PRIMAL.id, "label": PRIMAL.label,
                                                             "enabled": True}])
        self.assertEqual(self.server.worlds[WORLD]["modlistRevision"], 2)

    def test_a_stale_world_is_read_again_without_asking_twice(self):
        self.link()
        self.revision([PRIMAL])
        self.social.stale = 1
        took, done = self.run_step()
        self.assertEqual((done, len(self.asked)), ([1], 1))
        self.assertEqual([path for path, _ in self.social.calls], ["worlds/get", "worlds/update"] * 2)

    def test_a_removed_mod_with_its_own_save_says_its_items_are_lost(self):
        self.link()
        self.revision([PRIMAL])
        self.ctx.client_mods = SimpleNamespace(details={PRIMAL.id: SimpleNamespace(size=3 * 1024 ** 3)})
        with mock.patch("sharever_connect.mod_saves.owners", return_value=frozenset({S_PLUS.id})):
            self.run_step()
        (title, words, warning), _added, _removed, lost = self.asked[0]
        self.assertEqual(lost, [(S_PLUS.id, S_PLUS.label)])
        self.assertIn(S_PLUS.label, warning)
        self.assertIn("lost", warning)
        self.assertIn("Download: 3.0 GB.", words)

    def test_the_follow_choice_says_when_it_goes_in(self):
        words = dict((key, detail) for key, _title, detail in mods_dialogs.SYNC_CHOICES)
        self.assertIn("next start", words["follow"])
        self.assertNotIn("until you apply", words["follow"])


class StepAlwaysEnds(test_mods_follow.FollowAtStart):
    locals().update({name: None for name in dir(test_mods_follow.FollowAtStart) if name.startswith("test_")})

    def test_an_odd_answer_still_starts_the_world(self):
        self.link()
        self.revision_ = None
        with mock.patch.object(follow_view, "look", side_effect=TypeError("bad answer")):
            took, done = self.run_step()
        self.assertEqual((took, done), (True, [1]))
        self.assertEqual(self.social.calls, [])

    def test_a_mistake_reading_the_world_still_starts_it(self):
        self.link()
        self.newer()
        self.social.call = lambda path, body, callback, words="": callback({"revision": 7, "role": "owner",
                                                                           "mods": 5}, None, None) or True
        took, done = self.run_step()
        self.assertEqual(done, [1])

    def test_no_answer_at_all_starts_the_world_after_the_watchdog(self):
        self.link()
        self.newer()
        late = []
        self.social.call = lambda path, body, callback, words="": late.append((path, callback)) or True
        with mock.patch.object(follow_view, "WATCHDOG_MS", 50):
            took, done = self.run_step()
            self.assertEqual(done, [])
            deadline = time.monotonic() + 3
            while not done and time.monotonic() < deadline:
                APP.processEvents()
                time.sleep(0.01)
        self.assertEqual(done, [1], "Start goes on with the mods the world has")
        path, callback = late[0]
        callback({"worldId": WORLD, "revision": 7, "role": "owner", "mods": []}, None, None)   # it came after all
        self.assertEqual([p for p, _ in late], ["worlds/get"], "nothing is written once the world started")
        self.assertEqual(done, [1])


if __name__ == "__main__":
    unittest.main()
