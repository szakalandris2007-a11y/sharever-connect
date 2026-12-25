"""The Python suite's parts (scripts/suite_parts.py) and the gate that runs them: no test is left out, every failure is
named, also in a part that was cut off or crashed, and what measures time runs with nothing beside it."""

import contextlib
import importlib.util
import io
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]

# A measured time decides these tests, but their limits are whole seconds: a part beside them doesn't reach them.
WHOLE_SECONDS = {"b27_download", "session_end"}
# Words of a test that checks a short measured time.
MEASURES = re.compile(r"FRAME_BUDGET_S|BLOCK_LIMIT_MS|GUARD_BUDGET_MS|FrameWatchdog\(|"
                      r"assertLess(?:Equal)?\((?:max\(|sorted\()?(?:time\.(?:perf_counter|monotonic)\(\) - |"
                      r"slowest\b|took\b|spent\b|elapsed\b|gaps\b|worst\[0\])")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


parts = load(ROOT / "scripts" / "suite_parts.py", "suite_parts_tested")


class Plan(unittest.TestCase):
    def test_every_module_is_in_exactly_one_part_however_many_there_are(self):
        found = parts.modules()
        self.assertIn(__name__ if __name__ != "__main__" else "tests.test_suite_parts", found)
        for count in range(1, 9):
            plan = parts.plan(count)
            self.assertEqual(list(plan), parts.names(count))
            self.assertEqual(sorted(module for part in plan.values() for module in part), sorted(found))
            self.assertTrue(all(plan.values()), "no part is empty")

    def test_the_named_modules_exist(self):
        found = {parts._short(module) for module in parts.modules()}
        self.assertEqual((parts.ALONE | parts.FRAMES | set(parts.SECONDS)) - found, set())
        self.assertEqual(parts.ALONE & parts.FRAMES, set())

    def test_a_module_that_checks_a_short_time_runs_alone(self):
        for module in parts.modules():
            short = parts._short(module)
            if short in parts.ALONE | parts.FRAMES | WHOLE_SECONDS or short == "suite_parts":
                continue
            text = (ROOT / (module.replace(".", "/") + ".py")).read_text(encoding="utf-8")
            found = MEASURES.search(text)
            self.assertIsNone(found, f"{module} checks a measured time ({found and found.group()}): name it in ALONE in "
                                     "scripts/suite_parts.py, so nothing beside it makes it slow")

    def test_no_limit_was_raised(self):
        self.assertEqual(parts.LIMIT_S, 1800)


class FakeSuite(unittest.TestCase):
    """A small suite of its own in a temporary folder, run by a copy of the script."""

    FILES = {}

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        (self.root / "scripts").mkdir()
        (self.root / "tests").mkdir()
        shutil.copy(ROOT / "scripts" / "suite_parts.py", self.root / "scripts")
        self.write("__init__", "")
        self.parts = load(self.root / "scripts" / "suite_parts.py", "suite_parts_copy")

    def write(self, name, text):
        (self.root / "tests" / f"{name}.py").write_text(text, encoding="utf-8")

    def case(self, name, body):
        self.write(name, "import os, subprocess, sys, time, unittest\n\n\nclass T(unittest.TestCase):\n"
                   + "\n".join("    " + line for line in body.splitlines()) + "\n")

    def run_part(self, *modules, limit=60):
        return self.parts.run_part("1/2", [f"tests.{module}" for module in modules], limit)

    def test_a_good_part_passes_and_counts_its_tests(self):
        self.case("test_a", "def test_1(self): pass\n@unittest.skip('not here')\ndef test_2(self): pass")
        passed, words, tests = self.run_part("test_a")
        self.assertTrue(passed, words)
        self.assertEqual(tests, 2)
        self.assertIn("part 1/2: 1 modules, 2 tests", words)
        self.assertIn("1 skipped", words)

    def test_a_class_skipped_whole_is_not_missing(self):
        self.case("test_a", "@classmethod\ndef setUpClass(cls): raise unittest.SkipTest('no')\ndef test_1(self): pass")
        passed, words, _ = self.run_part("test_a")
        self.assertTrue(passed, words)

    def test_every_failure_is_named(self):
        self.case("test_a", "def test_1(self): self.assertEqual(1, 2)\ndef test_2(self): raise KeyError('k')\n"
                            "def test_3(self):\n    for n in (1, 2):\n        with self.subTest(n=n): self.fail('sub')")
        self.write("test_b", "import nothing_like_this\n")
        self.case("test_c", "@classmethod\ndef setUpClass(cls): raise OSError('no room')\ndef test_1(self): pass")
        passed, words, _ = self.run_part("test_a", "test_b", "test_c")
        self.assertFalse(passed)
        for part in ("FAIL: test_1 (tests.test_a.T.test_1)", "AssertionError: 1 != 2",
                     "ERROR: test_2 (tests.test_a.T.test_2)", "KeyError: 'k'",
                     "FAIL: test_3 (tests.test_a.T.test_3) (n=1)", "FAIL: test_3 (tests.test_a.T.test_3) (n=2)",
                     "ERROR: test_b (", "nothing_like_this", "ERROR: setUpClass (tests.test_c.T)", "no room"):
            self.assertIn(part, words)

    def test_a_part_cut_off_names_the_test_it_was_in_and_the_failures_before(self):
        self.case("test_a", "def test_1(self): self.fail('early')")
        self.case("test_b", "def test_1(self):\n"
                            "    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                            "    time.sleep(60)\ndef test_2(self): pass")
        began = time.monotonic()
        passed, words, _ = self.run_part("test_a", "test_b", limit=6)
        self.assertLess(time.monotonic() - began, 40, "the process it left behind doesn't hold the part")
        self.assertFalse(passed)
        self.assertIn("FAIL: test_1 (tests.test_a.T.test_1)", words)
        self.assertRegex(words, r"ERROR: part 1/2 timed out after 6 s in tests\.test_b\.T\.test_1 "
                                r"\(which had run for up to \d+ s\); 1 of 3 tests hadn't begun")

    def test_a_part_that_hangs_while_loading_says_so(self):
        self.write("test_a", "import time\ntime.sleep(60)\n")
        passed, words, _ = self.run_part("test_a", limit=3)
        self.assertFalse(passed)
        self.assertIn("timed out after 3 s while its modules were loading", words)

    def test_a_part_that_ends_in_the_middle_names_the_test(self):
        self.case("test_a", "def test_1(self): os._exit(0)\ndef test_2(self): pass")
        passed, words, _ = self.run_part("test_a")
        self.assertFalse(passed, "even with exit code 0")
        self.assertIn("ended without finishing (exit code 0) in tests.test_a.T.test_1", words)

    def test_a_clock_a_test_replaces_doesnt_stop_the_run(self):
        self.case("test_a", "def test_1(self):\n    from unittest import mock\n"
                            "    self.enterContext(mock.patch('time.monotonic', side_effect=[]))\n    self.fail('x')")
        _passed, words, _ = self.run_part("test_a")
        self.assertIn("AssertionError: x", words)
        self.assertNotIn("without finishing", words)

    def checked(self, count=2, plan=None):
        """The check in a process of its own, as the gate runs it (it loads modules named tests.*)."""
        code = ("import json, sys; sys.path[:0] = [r'%s', r'%s']; import suite_parts as s; plan = %r; "
                "print(json.dumps(s.check(%d, parts=plan)))" % (self.root, self.root / "scripts", plan, count))
        import json
        import subprocess
        done = subprocess.run([sys.executable, "-c", code], cwd=self.root, stdin=subprocess.DEVNULL, text=True,
                              capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_check_finds_a_module_left_out_or_run_twice(self):
        for name in ("test_a", "test_b", "test_pop", "test_motion"):
            self.case(name, "def test_1(self): pass\ndef test_2(self): pass")
        problems, total, each = self.checked()
        self.assertEqual((problems, total), ([], 8))
        self.assertEqual(sum(each.values()), 8)
        problems, *_ = self.checked(plan={"1/1": ["tests.test_a", "tests.test_pop", "tests.test_motion"]})
        self.assertIn("tests.test_b is in 0 parts, not in one.", problems)
        self.assertIn("No part runs tests.test_b.T.test_2 (1 missing).", problems)
        problems, *_ = self.checked(plan={"1/2": ["tests.test_a", "tests.test_b", "tests.test_pop"],
                                          "2/2": ["tests.test_a", "tests.test_motion"]})
        self.assertIn("tests.test_a is in 2 parts, not in one.", problems)
        self.assertIn("The parts run tests.test_a.T.test_1 too often (1 more).", problems)

    def test_a_new_module_comes_in_by_itself_also_in_a_folder(self):
        self.case("test_a", "def test_1(self): pass")
        self.assertEqual(self.checked()[1], 1)
        (self.root / "tests" / "more").mkdir()
        self.write("more/__init__", "")
        self.case("more/test_new", "def test_1(self): pass")
        problems, total, each = self.checked()
        self.assertEqual((problems, total, sum(each.values())), ([], 2, 2))

    def test_a_module_that_doesnt_load_fails_the_check(self):
        self.write("test_a", "import nothing_like_this\n")
        self.assertIn("nothing_like_this", self.checked()[0][0])


class Gate(unittest.TestCase):
    def setUp(self):
        self.gate = load(ROOT / "scripts" / "release_gate.py", "release_gate_tested")

    def test_what_measures_time_runs_after_the_others_and_one_at_a_time(self):
        lock, running, seen = threading.Lock(), set(), {}

        def run_part(name, modules):
            with lock:
                running.add(name)
                seen[name] = set(running)
            time.sleep(0.05)
            with lock:
                seen[name] |= running
                running.discard(name)
            return True, f"part {name}", len(modules)

        result = self.gate.python_tests(3, run_part)
        self.assertEqual(result.state, "passed")
        self.assertEqual(list(seen)[3:], ["alone", "frames"])
        self.assertEqual((seen["alone"], seen["frames"]), ({"alone"}, {"frames"}))
        self.assertTrue(any(len(seen[f"{n}/3"]) > 1 for n in (1, 2, 3)), "the others run side by side")

    def test_one_failed_part_fails_the_step_and_every_failure_is_shown(self):
        bad = {"2/3": "FAIL: test_a (t.T.test_a)", "alone": "FAIL: test_b (t.T.test_b)"}
        result = self.gate.python_tests(3, lambda name, _: (name not in bad, bad.get(name, f"part {name}"), 5))
        self.assertEqual(result.state, "failed")
        for words in bad.values():
            self.assertIn(words, result.detail)

    def test_one_part_runs_only_its_modules(self):
        asked = []
        run_part = lambda name, modules: asked.append((name, modules)) or (True, "part", 1)
        self.assertEqual(self.gate.python_part("2/6", run_part).state, "passed")
        self.assertEqual(asked, [("2/6", parts.plan(6)["2/6"])])
        self.assertEqual(self.gate.python_part("frames", run_part).state, "passed")
        for wrong in ("7/6", "0/6", "fast"):
            self.assertEqual(self.gate.python_part(wrong, run_part).state, "failed", wrong)
        self.assertEqual(len(asked), 2)

    def test_a_failure_becomes_one_annotation_with_every_name(self):
        detail = ("FAIL: test_a (t.T.test_a)\nTraceback (most recent call last):\nAssertionError: 100% wrong\n\n"
                  "ERROR: part 1/6 timed out after 1800 s in t.T.test_b")
        said = self.gate.annotation(self.gate.Result("python", "failed", detail))
        self.assertNotIn("\n", said)
        for part in ("::error title=Release gate::[FAILED] python", "FAIL: test_a (t.T.test_a)", "100%25 wrong",
                     "timed out after 1800 s in t.T.test_b"):
            self.assertIn(part, said)
        self.assertNotIn("Traceback", said)

    def main(self, *args, github="true"):
        out = io.StringIO()
        with mock.patch.dict("os.environ", {"GITHUB_ACTIONS": github}), contextlib.redirect_stdout(out):
            code = self.gate.main(list(args))
        return code, out.getvalue()

    def test_a_failed_part_fails_the_job_also_when_it_only_informs(self):
        failed = self.gate.Result("python", "failed", "FAIL: test_a (t.T.test_a)")
        with mock.patch.object(self.gate, "python_part", return_value=failed):
            code, out = self.main("--part", "frames", "--inform")
            self.assertEqual(code, 1)
            self.assertIn("::warning title=Release gate::", out)
            self.assertIn("PART frames: FAILED", out)
            self.assertNotIn("RELEASE GATE", out, "one part is not the gate")
            self.assertNotIn("::", self.main("--part", "frames", github="")[1], "annotations are for GitHub")

    def test_the_rest_checks_the_parts_and_runs_no_part(self):
        good = lambda name: mock.Mock(return_value=self.gate.Result(name, "passed", ""))
        with mock.patch.multiple(self.gate, version_check=good("version"), contract_tests=good("contract"),
                                 parts_check=good("parts"), go_tests=good("go"), python_tests=mock.DEFAULT) as held:
            self.assertEqual(self.main("--rest", "--parts", "6")[0], 0)
            self.gate.parts_check.assert_called_once_with(6)
            held["python_tests"].assert_not_called()


class Workflows(unittest.TestCase):
    """Each workflow runs every part once, each in a job of its own, and nothing in them may write."""

    def jobs(self, name):
        text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
        head, _, body = text.partition("\njobs:\n")
        found = re.split(r"(?m)^  (\w+):\n", body)[1:]
        return head, dict(zip(found[::2], found[1::2]))

    def test_every_part_runs_once(self):
        for name in ("ci.yml", "release-gate.yml"):
            with self.subTest(workflow=name):
                _, jobs = self.jobs(name)
                ran = []
                for job in jobs.values():
                    matrix = re.search(r'(?m)^        part: \[(.+)\]$', job)
                    for part in re.findall(r"release_gate\.py --part (\S+(?: matrix\.part \}\})?)", job):
                        ran += re.findall(r'"([^"]+)"', matrix.group(1)) if part.startswith("${{") else [part]
                count = int(re.search(r"--rest --parts (\d+)", jobs["checks"]).group(1))
                self.assertEqual(sorted(ran), sorted(parts.names(count)))

    def test_the_gate_job_needs_every_deciding_job(self):
        for name in ("ci.yml", "release-gate.yml"):
            _, jobs = self.jobs(name)
            self.assertIn("needs: [checks, python]", jobs["gate"], name)
            self.assertIn("if: always()", jobs["gate"], name)
            self.assertNotIn("continue-on-error", jobs["python"] + jobs["checks"] + jobs["gate"], name)

    def test_they_only_read_and_need_no_secrets(self):
        for name in ("ci.yml", "release-gate.yml"):
            head, jobs = self.jobs(name)
            self.assertIn("permissions:\n  contents: read\n", head)
            self.assertNotIn("permissions:", "".join(jobs.values()), name)
            self.assertNotIn("secrets", "".join(jobs.values()), name)


if __name__ == "__main__":
    unittest.main()
