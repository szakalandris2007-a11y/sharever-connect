"""0.5.3: a change saved while a world starts ends that start on sharever.app. Connect asks first, and says why a start
ended when someone changed the world elsewhere."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from sharever_connect.command_execution import Outcome, WORLD_CHANGED
from sharever_connect.command_qt import start_failure
from sharever_connect.command_worker import OFFLINE_AUTHORITY
from sharever_connect.views.start_guard import KEPT, StartGuard, starting_where
from tests import test_commands
from tests.test_final7 import START
from tests.test_commands import envelope

WORLD = "0F0F0F0F-1111-4222-8333-444444444444"
KEY = WORLD.replace("-", "").lower()


def page(step="files", key=KEY, status="stopped", here=True):
    row = {"worldId": WORLD.lower(), "name": "Rexland", "status": status, "hostIsThisDevice": here}
    view = MagicMock()
    view.start_step.return_value, view.starting_key.return_value = step, key
    view.web.by_id.return_value = {WORLD.lower(): row}
    return view


class Guard(unittest.TestCase):
    def test_only_a_start_under_way_asks(self):
        ask = MagicMock()
        for view in (page(step=None), page(key="a" * 32), None):
            self.assertIsNone(StartGuard(view, ask).allow({"worldId": WORLD}))
        ask.assert_not_called()

    def test_keep_starting_sends_nothing_and_save_stops_the_start(self):
        view = page()
        self.assertIs(StartGuard(view, lambda *a: False).allow({"worldId": WORLD}), False)
        saved = StartGuard(view, lambda *a: True).allow({"worldId": WORLD})
        view.ctx.hosting.stop_starting.assert_not_called()   # not before the change is really saved
        saved(WORLD)
        view.ctx.hosting.stop_starting.assert_called_once_with()

    def test_a_start_that_ended_while_saving_is_not_stopped(self):
        view = page()
        saved = StartGuard(view, lambda *a: True).allow({"worldId": WORLD})
        view.start_step.return_value = None
        saved(WORLD)
        view.ctx.hosting.stop_starting.assert_not_called()

    def test_a_start_on_another_pc_asks_too(self):
        view = page(step=None, status="starting", here=False)
        self.assertEqual(starting_where(view, WORLD), "elsewhere")
        asked = []
        saved = StartGuard(view, lambda *a: asked.append(a) or True).allow({"worldId": WORLD})
        self.assertIn("on another PC", asked[0][1])
        saved(WORLD)
        view.ctx.hosting.stop_starting.assert_not_called()


class Call(unittest.TestCase):
    """The one call every page's change goes through."""

    def model(self, answer):
        from sharever_connect.social_qt import SocialModel
        sent = []
        model = SimpleNamespace(update_guard=lambda body: answer, features=SimpleNamespace(settled=True, outgoing=dict),
                                client=SimpleNamespace(parity=lambda path, body: sent.append(path) or {"revision": 2}))
        model.world_updated = model.world_read = SimpleNamespace(emit=lambda *told: None)
        model._submit = lambda work, done, **_: done(work(), None) or True
        model._probe = lambda: None
        return lambda path, then: SocialModel.call(model, path, {"worldId": WORLD}, then), sent

    def test_declined_is_told_and_not_sent(self):
        call, sent = self.model(False)
        got = []
        self.assertTrue(call("worlds/update", lambda *a: got.append(a)))
        self.assertEqual((got, sent), ([(None, KEPT, "kept_start")], []))
        call("worlds/get", lambda *a: got.append(a))
        self.assertEqual(sent, ["worlds/get"])   # reading never asks

    def test_saved_first_then_stopped(self):
        order = []
        call, sent = self.model(lambda world_id: order.append((world_id, list(sent))))
        call("worlds/update", lambda *a: order.append(a))
        self.assertEqual(order, [(WORLD, ["worlds/update"]), ({"revision": 2}, None, None)])


class Reasons(test_commands.Commands):
    """Someone changed the world on another PC or on the website while it starts here."""

    def test_a_loading_start_is_not_called_a_lost_connection(self):
        work = self.start_claim(envelope("world.start", payload=START))
        for _ in range(OFFLINE_AUTHORITY // 10 + 6):
            self.now += 10
            self.worker.tick()
            while self.device.requests and self.worker.inflight:
                self.reply("progress", error="conflict", status=409)
                self.device.requests.clear()
        self.assertTrue(work.lease.authority_lost)
        self.assertTrue(work.lease.changed)

    def test_a_step_that_went_well_has_no_next_one(self):
        done = Outcome("succeeded", "ok")
        self.assertIsNone(start_failure("world.prepare", done))
        self.assertEqual(start_failure("world.prepare", done, changed=True)["reason"], WORLD_CHANGED)
        self.assertIsNone(start_failure("world.start", done, changed=True))   # it runs


def load_tests(loader, _tests, _pattern):
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(Guard))
    suite.addTests(loader.loadTestsFromTestCase(Call))
    suite.addTests(Reasons(name) for name in ("test_a_loading_start_is_not_called_a_lost_connection",
                                              "test_a_step_that_went_well_has_no_next_one"))
    return suite


if __name__ == "__main__":
    unittest.main()
