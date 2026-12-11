"""Hosting, downloads and save transfers keep running whatever the power settings (0.4.8: the laptop)."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import keep_awake
from sharever_connect.keep_awake import (POWER_REQUEST_DISPLAY, POWER_REQUEST_EXECUTION, POWER_REQUEST_SYSTEM,
                                         KeepAwake, LidWhileHosting, PowerRequest, modern_standby, on_battery,
                                         wants_awake)
from sharever_connect.local import valid_preference
from sharever_connect.preparation_io import PrepareCancelled, PrepareError
from sharever_connect.server_preparation import RETRY_TEXT, with_retries


class FakeApi:
    def __init__(self):
        self.calls = []

    def open(self):
        self.calls.append(("open",))
        return 42

    def set(self, handle, kind):
        self.calls.append(("set", kind))

    def clear(self, handle, kind):
        self.calls.append(("clear", kind))

    def close(self, handle):
        self.calls.append(("close",))


class PowerRequestTests(unittest.TestCase):
    def test_system_and_execution_while_working_and_the_screen_on_modern_standby(self):
        api = FakeApi()
        awake = KeepAwake(lambda flags: True, PowerRequest(api))
        awake.update(True)
        self.assertEqual(set(api.calls[1:]), {("set", POWER_REQUEST_SYSTEM), ("set", POWER_REQUEST_EXECUTION)})
        api.calls.clear()
        awake.update(True, screen=True)
        self.assertEqual(api.calls, [("set", POWER_REQUEST_DISPLAY)])
        self.assertTrue(awake.screen)
        api.calls.clear()
        awake.release()
        self.assertEqual(api.calls[-1], ("close",))
        self.assertEqual({call for call in api.calls if call[0] == "clear"},
                         {("clear", POWER_REQUEST_SYSTEM), ("clear", POWER_REQUEST_EXECUTION),
                          ("clear", POWER_REQUEST_DISPLAY)})
        self.assertFalse(awake.on)

    def test_the_screen_is_never_held_without_work(self):
        api = FakeApi()
        awake = KeepAwake(lambda flags: True, PowerRequest(api))
        awake.update(False, screen=True)
        self.assertEqual(api.calls, [])

    def test_a_failing_request_still_keeps_the_execution_state(self):
        class Broken(FakeApi):
            def open(self):
                return None
        states = []
        awake = KeepAwake(lambda flags: states.append(flags) or True, PowerRequest(Broken()))
        self.assertTrue(awake.update(True))
        self.assertTrue(awake.on)
        self.assertEqual(len(states), 1)

    def test_downloads_and_save_transfers_keep_the_pc_awake_too(self):
        stopped = SimpleNamespace(process_running=False, phase=SimpleNamespace(name="STOPPED"))
        self.assertFalse(wants_awake(stopped))
        self.assertTrue(wants_awake(stopped, working=True))

    def test_modern_standby_and_battery_are_read(self):
        self.assertTrue(modern_standby(lambda: 1))
        self.assertFalse(modern_standby(lambda: 0))
        self.assertIs(on_battery(lambda: True), True)
        self.assertIsInstance(modern_standby(), bool)   # the real call on this PC never raises


class FakeLid:
    def __init__(self, values=(1, 1), present=True, writable=True):
        self.values, self.lid, self.writable, self.writes = tuple(values), present, writable, []

    def present(self):
        return self.lid

    def read(self):
        return self.values

    def write(self, ac, dc):
        self.writes.append((ac, dc))
        if self.writable:
            self.values = (ac, dc)
        return self.writable


class LidTests(unittest.TestCase):
    def store(self):
        saved = {"value": None}
        return saved, (lambda: saved["value"]), (lambda value: saved.__setitem__("value", value))

    def test_held_while_hosting_and_put_back_after(self):
        control = FakeLid((1, 2))
        saved, get, put = self.store()
        lid = LidWhileHosting(control, get, put)
        self.assertTrue(lid.needs_tip())
        self.assertTrue(lid.hold())
        self.assertEqual(control.values, (0, 0))
        self.assertEqual(saved["value"], [1, 2])
        self.assertTrue(lid.hold())                      # twice: still the plan's own values saved
        self.assertEqual(saved["value"], [1, 2])
        self.assertTrue(lid.release())
        self.assertEqual(control.values, (1, 2))
        self.assertIsNone(saved["value"])

    def test_after_a_crash_the_next_start_puts_it_back(self):
        control = FakeLid((0, 0))
        saved, get, put = self.store()
        put([1, 1])
        LidWhileHosting(control, get, put).release()
        self.assertEqual(control.values, (1, 1))

    def test_no_tip_on_a_desktop_or_when_the_lid_does_nothing(self):
        saved, get, put = self.store()
        self.assertFalse(LidWhileHosting(FakeLid(present=False), get, put).needs_tip())
        self.assertFalse(LidWhileHosting(FakeLid((0, 0)), get, put).needs_tip())

    def test_a_refused_change_keeps_nothing_saved(self):
        saved, get, put = self.store()
        self.assertFalse(LidWhileHosting(FakeLid(writable=False), get, put).hold())
        self.assertIsNone(saved["value"])

    def test_preferences(self):
        self.assertTrue(valid_preference("lid_while_hosting", "ask"))
        self.assertFalse(valid_preference("lid_while_hosting", "maybe"))
        self.assertTrue(valid_preference("lid_restore", [1, 2]))
        self.assertTrue(valid_preference("lid_restore", None))
        self.assertFalse(valid_preference("lid_restore", [1, 9]))


class RetryTests(unittest.TestCase):
    def test_a_dropped_connection_is_tried_again_and_says_so(self):
        reports, tries = [], []

        def attempt():
            tries.append(1)
            if len(tries) < 3:
                error = PrepareError("dropped")
                error.kind = "network"
                raise error
            return "done"

        cancel = SimpleNamespace(is_set=lambda: False)
        self.assertEqual(with_retries(attempt, cancel, reports.append, waits=(2, 2, 2), sleep=lambda _: None), "done")
        self.assertEqual(len(tries), 3)
        self.assertEqual(reports[0].stage, RETRY_TEXT)
        self.assertIn("Try 2 of 4", reports[0].detail)

    def test_other_failures_and_the_last_try_are_raised(self):
        cancel = SimpleNamespace(is_set=lambda: False)

        def full():
            error = PrepareError("disk")
            error.kind = "space"
            raise error

        with self.assertRaises(PrepareError):
            with_retries(full, cancel, lambda _: None, waits=(1,), sleep=lambda _: None)
        calls = []

        def dropped():
            calls.append(1)
            error = PrepareError("dropped")
            error.kind = "steam"
            raise error

        with self.assertRaises(PrepareError):
            with_retries(dropped, cancel, lambda _: None, waits=(1, 1), sleep=lambda _: None)
        self.assertEqual(len(calls), 3)

    def test_cancel_stops_the_wait(self):
        def dropped():
            error = PrepareError("dropped")
            error.kind = "network"
            raise error

        with self.assertRaises(PrepareCancelled):
            with_retries(dropped, SimpleNamespace(is_set=lambda: True), lambda _: None, waits=(5,),
                         sleep=lambda _: None)


class DiagnosticsTests(unittest.TestCase):
    def test_says_whether_it_keeps_the_pc_awake_and_why(self):
        from sharever_connect.views.diagnostics import awake_check
        title, detail, tone = awake_check(SimpleNamespace(hosting=SimpleNamespace(awake=(True, True))), battery=False)
        self.assertEqual(title, "Sleep and power")
        self.assertIn("Keeping this PC awake: yes", detail)
        self.assertIn("Modern Standby", detail)
        self.assertEqual(tone, "success")
        title, detail, tone = awake_check(SimpleNamespace(hosting=SimpleNamespace(awake=(False, False))), battery=True)
        self.assertIn("only while hosting", detail)
        self.assertIn("plug in the charger", detail)
        self.assertEqual(tone, "warning")


class ResumeTests(unittest.TestCase):
    def test_a_download_stopped_by_a_dropped_connection_goes_on_after_a_wake(self):
        from sharever_connect.preparation_panel import PreparationJobs
        jobs = SimpleNamespace(dropped=True, busy=False, started=[])
        jobs.start = lambda: (jobs.started.append(1), setattr(jobs, "busy", True))
        self.assertTrue(PreparationJobs.resume_after_wake(jobs))
        self.assertEqual(jobs.started, [1])
        self.assertFalse(PreparationJobs.resume_after_wake(jobs))   # once


if __name__ == "__main__":
    unittest.main()
