"""0.5.6: Join starts only when every mod is really ready; a mod mismatch never reaches ARK."""

import itertools
import unittest
from types import SimpleNamespace as NS

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from sharever_connect.client_mods import BY_STEAM, DOWNLOAD, INSTALL, MISSING, REPAIR, ModState
from sharever_connect.client_mods_qt import ClientModsModel, WorldMods
from sharever_connect.mod_sync import GET, READY, READY_CARD, RESTART, RESTARTS, STEAM_CARD, Readiness, Step
from sharever_connect.views import join_gate as gate

A, B = "1681125667", "839162288"
WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"


def step(number, action, why="", title=""):
    return Step(number, title or f"Name {number[:2]}", 1, action, None, None, None, BY_STEAM, why)


class GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def join(self, ready, *, sure=True, absent=(), presses="main", ark_open=False, mods=(A,), hosted=(), engine=True):
        """may_join with this picture of the PC. ``presses``: "main", "close" or "without", for every question."""
        self.did, self.asked, self.opened, self.toasts = [], [], [], []
        test = self
        states = tuple(ModState(number, "", 1, MISSING, None) for number in absent)
        self.model = model = ClientModsModel(NS(parity=True, call=lambda *a: None), "tools")
        self.addCleanup(model.close)
        model.lists = {WORLD: (tuple(mods), model.now())}
        model.hosted, model.looked, model.engine = set(hosted), True, object() if engine else None
        model.sync = NS(readiness=lambda _id, world=None: ready)
        model.knows_for_join = lambda _id: sure
        model.is_fresh = lambda _id: sure
        model.world = lambda _id: WorldMods(states)
        model.download = lambda world_id: test.did.append("get")
        model.repair = lambda world_id, numbers: test.did.append(("repair", tuple(numbers)))
        model.steam.follow = lambda: test.did.append("follow")
        self.ctx = NS(client_mods=model, hosting=NS(ark_client_open=ark_open),
                      window=NS(toast=lambda *a: test.toasts.append(a)))
        looks = []

        class Question(gate.JoinQuestion):
            def exec(self):
                test.asked.append((self.heading.text(), self.detail.text(), self.confirm_button.text(),
                                   self.without is not None))
                if presses == "without" and self.without is not None:
                    self.without.click()
                    return self.result()
                return QDialog.DialogCode.Accepted if presses == "main" else QDialog.DialogCode.Rejected

        def look(ctx, world_id):
            looks.append(1)
            if len(looks) > 3:
                raise AssertionError("asked again and again")

        self.looks = looks
        return gate.may_join(self.ctx, WORLD, "Ragnarok", None, look, Question,
                             lambda address: self.opened.append(address) or True)

    def card(self, *steps, kind=STEAM_CARD):
        return Readiness(kind, steps=steps, todo=tuple(s for s in steps if s.action == GET))

    def test_everything_ready_asks_nothing(self):
        self.assertTrue(self.join(self.card(step(A, READY), kind=READY_CARD)))
        self.assertEqual((self.asked, len(self.looks)), ([], 1))
        self.assertTrue(self.join(None, mods=()), "a world without mods")

    def test_what_surely_isnt_ready_never_joins_whatever_is_pressed(self):
        cases = {"restart": self.card(step(A, RESTART), kind=RESTARTS), "loading": self.card(step(A, GET, DOWNLOAD)),
                 "install": self.card(step(A, GET, INSTALL)), "repair": self.card(step(A, GET, REPAIR)),
                 "absent": self.card(step(A, GET))}
        for (name, ready), presses, ark_open in itertools.product(cases.items(), ("main", "close", "without"),
                                                                  (False, True)):
            with self.subTest(name, presses=presses, ark_open=ark_open):
                self.assertFalse(self.join(ready, presses=presses, ark_open=ark_open,
                                           absent=(A,) if name == "absent" else ()))
                self.assertFalse(self.asked[0][3], "no way through")
                self.assertNotIn("anyway", " ".join(map(str, self.asked[0])))

    def test_the_main_button_does_what_helps(self):
        self.join(self.card(step(A, GET), step(B, GET, INSTALL)), absent=(A,))
        self.assertEqual((self.did, self.asked[0][2]), (["get", "follow"], "Get it in Steam"))
        self.join(self.card(step(A, GET, DOWNLOAD)))
        self.assertEqual(self.opened, [gate.STEAM_DOWNLOADS])
        self.join(self.card(step(A, GET, INSTALL)))
        self.assertEqual((self.opened, self.asked[0][2]), ([gate.STEAM_LAUNCH], "Open ARK"))
        self.join(self.card(step(A, GET, INSTALL)), ark_open=True)
        self.assertEqual((self.opened, self.asked[0][2]), ([], "OK"))
        self.join(self.card(step(A, GET, REPAIR), step(B, GET, INSTALL)))
        self.assertEqual(self.did[0], ("repair", (A,)))
        self.join(self.card(step(A, GET, REPAIR)), ark_open=True)
        self.assertEqual(self.did, ["follow"], "nothing is removed while ARK is open")
        self.join(self.card(step(A, RESTART), kind=RESTARTS), hosted=(WORLD,))
        self.assertIn("Restart the world, then press Join", self.asked[0][1])

    def test_no_answer_is_said_and_only_the_quiet_line_joins(self):
        ready = self.card(step(A, READY), kind=READY_CARD)
        self.assertTrue(self.join(ready, sure=False, presses="without"))
        self.assertEqual(self.asked[0][2:], ("Check again", True))
        self.assertFalse(self.join(ready, sure=False, presses="close"))
        self.assertTrue(self.join(None, sure=False, presses="without"))
        with self.assertRaisesRegex(AssertionError, "again and again"):
            self.join(ready, sure=False, presses="main")      # Check again looks again, and never joins by itself

    def test_not_ready_by_an_older_look_keeps_a_way_through(self):
        ready = self.card(step(A, GET, INSTALL))
        self.assertFalse(self.join(ready, sure=False))
        self.assertTrue(self.join(ready, sure=False, presses="without"))

    def test_without_ark_on_this_pc_join_itself_speaks(self):
        self.assertTrue(self.join(None, engine=False, sure=False))
        self.assertEqual(self.asked, [])

    def test_it_says_once_when_the_mods_are_ready(self):
        self.join(self.card(step(A, GET, INSTALL)))
        self.model.changed.emit()
        self.assertEqual(self.toasts, [])
        self.model.sync = NS(readiness=lambda _id, world=None: self.card(step(A, READY), kind=READY_CARD))
        self.model.changed.emit()
        self.model.changed.emit()
        self.assertEqual(self.toasts, [("Mods ready for Ragnarok", "Press Join on the world.", "success")])


class QuestionKeysTests(unittest.TestCase):
    """The real window: Enter, Esc and closing it never join."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_no_key_joins(self):
        for unsure, act in itertools.product((False, True), (
                lambda box: QTest.keyClick(box, Qt.Key.Key_Return), lambda box: QTest.keyClick(box, Qt.Key.Key_Escape),
                lambda box: box.close(), lambda box: box.confirm_button.click())):
            box = gate.JoinQuestion(None, "Title", "Words", "Check again", unsure=unsure)
            self.addCleanup(box.deleteLater)
            box.show()
            act(box)
            self.assertFalse(box.joins)
        box = gate.JoinQuestion(None, "Title", "Words", "Check again", unsure=True)
        self.addCleanup(box.deleteLater)
        box.show()
        box.without.click()
        self.assertTrue(box.joins)
        self.assertFalse(box.isVisible())


if __name__ == "__main__":
    unittest.main()
