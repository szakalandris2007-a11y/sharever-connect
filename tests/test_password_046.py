"""0.4.6: a crew world's server password is the owner's to set, and it goes to the crew with the world's saves."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect.world_access import Access, WorldAccess, arrived, secret, travelling, valid_secret
from tests.test_handover import KEY, WORLD_ID
from tests.test_world_access import Mirror

try:
    from tests import test_handover_e2e   # by its module: a test class imported by name runs again here
except Exception:   # noqa: BLE001
    test_handover_e2e = None


class CarriedTests(unittest.TestCase):
    def test_the_newer_password_wins(self):
        play = travelling(Access("Raptor-42", 8))
        carried = secret(Access("Raptor-42", password_set_at=200.0))
        self.assertTrue(valid_secret(carried))
        self.assertEqual(arrived(Access(), play, carried).password, "Raptor-42")
        self.assertFalse(arrived(Access(), play, carried).needs_password)
        newer_here = Access("Trike-77", password_set_at=300.0)
        self.assertEqual(arrived(newer_here, play, carried).password, "Trike-77")    # an older one never replaces it
        removed = secret(Access("", password_set_at=400.0))
        self.assertEqual(removed, {"value": "", "setAt": 400.0})
        after = arrived(newer_here, travelling(Access()), removed)
        self.assertEqual((after.password, after.needs_password), ("", False))     # the owner removed it

    def test_a_package_from_an_older_connect_still_asks(self):
        play = travelling(Access("Raptor-42"))
        self.assertTrue(arrived(Access(), play, None).needs_password)
        self.assertTrue(arrived(Access(), play, {"value": "x", "setAt": 1}).needs_password)   # invalid: ignored
        self.assertIsNone(secret(Access()))
        self.assertFalse(valid_secret({"value": "Raptor-42", "setAt": float("nan")}))
        self.assertFalse(valid_secret({"value": "Raptor-42", "setAt": 1, "extra": 1}))

    def test_the_time_it_was_set_is_kept(self):
        store = WorldAccess(Path(self.enterContext(tempfile.TemporaryDirectory())) / "a.dpapi", Mirror())
        store.set(KEY, Access("Raptor-42", password_set_at=123.5))
        self.assertEqual(store.get(KEY).password_set_at, 123.5)
        with self.assertRaises(ValueError):
            store.set(KEY, Access("Raptor-42", password_set_at=-1))


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, access, owner):
        from sharever_connect.views.worlds import AccessDialog
        world = SimpleNamespace(title="Crew Island", studio=True)
        dialog = AccessDialog(None, world, access, owner=owner)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_only_the_owner_changes_it(self):
        crew = self.dialog(Access("Raptor-42", password_set_at=5.0), owner=False)
        self.assertFalse(crew.password.isEnabled())
        crew.password.setText("Mine-1234")
        self.assertEqual(crew.access().password, "Raptor-42")
        self.assertEqual(crew.access().password_set_at, 5.0)
        owner = self.dialog(Access("Raptor-42", password_set_at=5.0), owner=True)
        owner.password.setText("Trike-77")
        self.assertEqual(owner.access().password, "Trike-77")
        self.assertGreater(owner.access().password_set_at, 5.0)
        unchanged = self.dialog(Access("Raptor-42", password_set_at=5.0), owner=True)
        self.assertEqual(unchanged.access().password_set_at, 5.0)

    def test_a_missing_password_can_be_filled_in(self):
        crew = self.dialog(Access(needs_password=True), owner=False)
        self.assertTrue(crew.password.isEnabled())


@unittest.skipUnless(os.name == "nt" and test_handover_e2e is not None, "the hosting engine is Windows-only")
class TravelTest(test_handover_e2e.TwoPcHandoverTest if test_handover_e2e is not None else unittest.TestCase):
    def test_the_password_goes_to_the_crew_pc_with_the_save(self):
        self.host_engine.access.set(KEY, Access("Raptor-42", password_set_at=100.0))
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop")
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers, [(3, None, None)])
        here = self.pc_engine.access.get(KEY)
        self.assertEqual((here.password, here.password_set_at, here.needs_password), ("Raptor-42", 100.0, False))
        self.assertEqual(self.pc_engine.travelling_secret(KEY), {"value": "Raptor-42", "setAt": 100.0})


if __name__ == "__main__":
    unittest.main()
