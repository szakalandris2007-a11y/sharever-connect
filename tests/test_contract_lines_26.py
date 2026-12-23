"""build26: the once-per-run contract lines that confirm the live 2.14 server after an install. They say
"present"/"absent" or the contract minor, and never an id, name or value."""
import unittest

from sharever_connect import social

WORLD = "3f2a1c4e-9b7d-4e2a-8c1f-5d6e7f8a9b0c"


class ContractLines(unittest.TestCase):
    def setUp(self):
        social._FIELDS_NOTED.clear()
        social._MINOR_NOTED[0] = False
        social.watch_checkpoints(True)
        self.addCleanup(social._FIELDS_NOTED.clear)
        self.addCleanup(social.watch_checkpoints, False)
        self.addCleanup(lambda: social._MINOR_NOTED.__setitem__(0, False))

    def lines(self, call):
        with self.assertLogs("sharever_connect.contract", "INFO") as logs:
            call()
        return [record.getMessage() for record in logs.records]

    def test_worlds_get_says_whether_checkpoint_and_last_rollback_came_once(self):
        doc = {"id": WORLD, "checkpoint": {"seq": 4}, "lastRollback": {"at": "2026-12-23T10:00:00Z"}}
        lines = self.lines(lambda: social.note_fields("worlds/get", doc))
        self.assertIn("worlds/get fields: checkpoint present", lines)
        self.assertIn("worlds/get fields: lastRollback present", lines)
        self.assertFalse(any(WORLD in line or "2026" in line for line in lines))
        with self.assertNoLogs("sharever_connect.contract", "INFO"):
            social.note_fields("worlds/get", {"id": WORLD})   # once per run

    def test_absent_keys_are_said_absent(self):
        lines = self.lines(lambda: social.note_fields("worlds/get", {"id": WORLD}))
        self.assertIn("worlds/get fields: checkpoint absent", lines)
        self.assertIn("worlds/get fields: lastRollback absent", lines)

    def test_heartbeat_minor_is_logged_once_and_only_a_small_number(self):
        self.assertEqual(self.lines(lambda: social.note_minor(14)), ["heartbeat: contractMinor 14"])
        with self.assertNoLogs("sharever_connect.contract", "INFO"):
            social.note_minor(13)

    def test_odd_minor_values_are_never_echoed(self):
        self.assertEqual(self.lines(lambda: social.note_minor("secret-token")), ["heartbeat: contractMinor missing"])


if __name__ == "__main__":
    unittest.main()
