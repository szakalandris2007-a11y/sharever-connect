"""Then shut down this PC: the decision after an idle auto-stop, and Windows' countdown (fake runner)."""

import subprocess
import unittest
from types import SimpleNamespace

from sharever_connect import power
from sharever_connect.local import DEFAULTS, Preferences, valid_preference


def evidence(running=False, handovers=(), transfers=()):
    return SimpleNamespace(process_running=running, handovers=tuple(handovers), transfers=tuple(transfers))


class DecisionTests(unittest.TestCase):
    def test_goes_only_when_on_verified_and_nothing_else_needs_the_pc(self):
        self.assertTrue(power.after_auto_stop(True, stop_verified=True, evidence=evidence()).go)
        self.assertTrue(power.after_auto_stop(True, stop_verified=True).go)
        quiet = evidence(handovers=[SimpleNamespace(state=state) for state in ("done", "delivered", "failed", "superseded")],
                         transfers=[{"state": "done"}, {"state": "failed"}, {"state": "cancelled"}])
        self.assertEqual(power.after_auto_stop(True, stop_verified=True, evidence=quiet), power.Decision(True, ""))

    def test_refusals(self):
        cases = {
            "off": dict(enabled=False, stop_verified=True),
            "unverified": dict(enabled=True, stop_verified=False),
            "visiting": dict(enabled=True, stop_verified=True, visiting=True),
            "running": dict(enabled=True, stop_verified=True, evidence=evidence(running=True)),
            "handover": dict(enabled=True, stop_verified=True,
                             evidence=evidence(handovers=[SimpleNamespace(state="sending")])),
            "transfer": dict(enabled=True, stop_verified=True, evidence=evidence(transfers=[{"state": "running"}])),
        }
        for name, arguments in cases.items():
            with self.subTest(name):
                enabled = arguments.pop("enabled")
                decision = power.after_auto_stop(enabled, **arguments)
                self.assertFalse(decision.go)
                self.assertTrue(decision.reason.endswith("."))


class PreferenceTests(unittest.TestCase):
    def test_off_by_default_and_bool_only(self):
        self.assertFalse(Preferences().auto_shutdown_pc)
        self.assertIn("auto_shutdown_pc", DEFAULTS)
        self.assertTrue(valid_preference("auto_shutdown_pc", True))
        self.assertFalse(valid_preference("auto_shutdown_pc", 1))
        self.assertFalse(valid_preference("auto_shutdown_pc", "yes"))


class PowerOffTests(unittest.TestCase):
    def setUp(self):
        self.calls, self.codes, self.states = [], [], []

        def runner(arguments):
            self.calls.append(arguments)
            code = self.codes.pop(0) if self.codes else 0
            if isinstance(code, Exception):
                raise code
            return code
        self.power = power.PowerOff(runner, self.states.append)

    def test_start_runs_a_visible_cancelable_countdown_never_forced(self):
        self.assertTrue(self.power.start())
        self.assertEqual(self.calls, [["/s", "/t", "60", "/c", power.COMMENT]])
        self.assertNotIn("/f", self.calls[0])
        self.assertEqual(self.power.state, "pending")
        self.assertTrue(self.power.start())          # already counting down: nothing more
        self.assertEqual(len(self.calls), 1)
        self.assertLessEqual(len(power.COMMENT), 512)  # shutdown /c limit

    def test_cancel(self):
        self.assertTrue(self.power.cancel())           # nothing pending
        self.assertEqual(self.calls, [])
        self.power.start()
        self.assertTrue(self.power.cancel())
        self.assertEqual(self.calls[-1], ["/a"])
        self.assertEqual(self.states, ["pending", "cancelled"])

    def test_failures(self):
        self.codes = [1]
        self.assertFalse(self.power.start())
        self.assertEqual(self.power.state, "failed")
        self.codes = [OSError("missing"), subprocess.TimeoutExpired("shutdown", 15)]
        self.assertFalse(self.power.start())
        self.codes = [0, 1]
        self.assertTrue(self.power.start())
        self.assertFalse(self.power.cancel())          # Windows didn't confirm: still pending
        self.assertEqual(self.power.state, "pending")
