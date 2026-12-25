"""Then shut down this PC: the decision after an idle auto-stop, and Windows' countdown (fake runner)."""

import ast
import re
import subprocess
import unittest
from pathlib import Path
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
            "working": dict(enabled=True, stop_verified=True, working=True),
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

    def test_the_countdown_is_connects_own_and_cancel_never_asks_windows(self):
        self.power.cancel()                            # nothing pending
        self.power.start()
        self.assertEqual(self.power.state, "pending")
        self.power.cancel()
        self.assertEqual((self.states, self.calls), (["pending", "cancelled"], []))

    def test_windows_is_asked_once_with_no_time_and_no_force(self):
        self.assertTrue(self.power.ask())
        self.assertEqual((self.calls, self.power.state), ([["/s", "/t", "0"]], "asked"))

    def test_failures(self):
        self.codes = [1, OSError("missing"), subprocess.TimeoutExpired("shutdown", 15)]
        for _ in range(3):
            self.assertFalse(self.power.ask())
            self.assertEqual(self.power.state, "failed")

    def test_nothing_in_connect_can_close_programs_by_force(self):
        """Windows' help: a /t above 0 implies /f, and /f closes programs with unsaved work (24 Dec)."""
        root = Path(power.__file__).parent.parent
        callers = []
        for folder in ("sharever_connect", "sharever_network"):
            for path in (root / folder).rglob("*.py"):
                text = path.read_text(encoding="utf-8")
                if re.search(r"shutdown\.exe|ExitWindowsEx|Initiate(System)?Shutdown", text, re.I):
                    callers.append(path.name)
        self.assertEqual(callers, ["power.py"])
        tree = ast.parse(Path(power.__file__).read_text(encoding="utf-8"))
        words = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
                 and re.fullmatch(r"[/-]\w+", node.value)]
        self.assertEqual(sorted(words), ["/s", "/t"])
        lists = [ast.literal_eval(node) for node in ast.walk(tree) if isinstance(node, ast.List)
                 and all(isinstance(item, ast.Constant) for item in node.elts)]
        self.assertEqual(lists, [["/s", "/t", "0"]])
