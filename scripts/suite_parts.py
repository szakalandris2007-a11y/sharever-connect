"""The Python test suite in parts: which part a test module is in, the check that none is missing, and one part's run.

    python scripts/suite_parts.py --check 6     every module and every test is in exactly one part
    python scripts/suite_parts.py --list 6      the modules of each part

A module is in exactly one of these:

- "1/N" ... "N/N": every module that isn't named below. They may run beside each other (each run has empty app data
  folders of its own, tests/isolation.py). A new module lands here by itself.
- "alone" (ALONE): modules where a measured time decides a test. They run with nothing beside them, so the other
  parts can't make them fail, and their budgets stay what they are.
- "frames" (FRAMES): the frame-timing modules budgeted on the 240 Hz PC. Also with nothing beside them; a list of
  their own because the ui/* checks on GitHub only inform about them.

scripts/release_gate.py runs the parts. A new module that measures time goes into ALONE: tests/test_suite_parts.py
fails until it is there.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from time import monotonic   # by name, before any test loads: tests put clocks of their own in time.monotonic

ROOT = Path(__file__).resolve().parents[1]
LIMIT_S = 1800   # each part's own limit

FRAMES = frozenset("""
    cadence controls_motion feel fold_close_scrolled fold_shot frame_watchdog gradient_speed map_art_frames motion
    motion_frames receive_latency round2_frames shell_motion signin_frames startup_budget
""".split())

ALONE = frozenset("""
    b27_progress b27_tiles server_commands builder_fold_frames creatures_frames denied_folder
    crash_protection create_world fold_frames frame_clock free_memory_windows live many_worlds mod_gallery mod_sheet mods_browse
    mods_browse_cards own_admin pages_step4 paste_lines pop receive_smooth removal_ui sidebar_fold signin_glow slow_drive
    when_idle
""".split())

# About how many seconds the longer modules take (23 Dec, on the PC while it was busy); the others count as USUAL_S.
# Only for parts of about the same length: a wrong or missing number never leaves a module out.
USUAL_S = 3
SECONDS = {
    "every_fold": 140, "ui": 98, "settings_crash": 53, "fold_close": 47, "friends": 41, "crew_checkpoints": 40,
    "mods_host": 36, "help_search_real": 36, "web_start": 34, "no_clipping": 27, "smoke_pages": 27, "icon_buttons": 27,
    "help": 23, "mods_sheet_facts": 22, "home_welcome": 22, "games_help": 18, "guides_build18": 17, "mods_pager": 17,
    "friends_clicks": 17, "mod_store": 16, "takeover_048": 16, "help_guides": 16, "help_page": 15, "layout_048": 15,
    "world_pictures": 15, "big_screens": 13, "social": 13, "layout_fit": 12, "support_page": 12,
    "handover": 12, "rows_kept": 11, "world_page_states": 11, "world_overview": 11, "crew_hosting": 10,
    "swap_slide": 9, "damaged_save": 9, "picture_quality": 9, "signin_gate": 9, "mods_filters": 8,
    "signin_screen": 8,
    # alone
    "fold_frames": 121, "mods_browse_cards": 36, "mods_browse": 26, "sidebar_fold": 16, "crash_protection": 13,
    "many_worlds": 13, "pages_step4": 13, "mod_gallery": 11, "signin_glow": 8,
    # frames
    "frame_watchdog": 63, "fold_shot": 23, "feel": 17, "signin_frames": 14, "controls_motion": 11, "motion": 9,
}


def _short(module):
    return module.rpartition(".")[2].removeprefix("test_")


def modules(root=ROOT):
    """Every test module, found on disk as unittest's discovery finds them (packages too)."""
    found = []
    for path in sorted((root / "tests").rglob("test*.py")):
        found.append(".".join(path.relative_to(root).with_suffix("").parts))
    return found


def names(count):
    return [*(f"{number}/{count}" for number in range(1, count + 1)), "alone", "frames"]


def plan(count, found=None):
    """{part name: its modules}, the longest modules first, each into the part with the least to do."""
    found = modules() if found is None else found
    parts = {name: [] for name in names(count)}
    beside = []
    for module in found:
        short = _short(module)
        if short in ALONE or short in FRAMES:
            parts["frames" if short in FRAMES else "alone"].append(module)
        else:
            beside.append(module)
    load = {name: 0 for name in names(count)[:count]}
    for module in sorted(beside, key=lambda module: (-SECONDS.get(_short(module), USUAL_S), module)):
        name = min(load, key=load.get)   # the first of the least loaded
        parts[name].append(module)
        load[name] += SECONDS.get(_short(module), USUAL_S)
    return {name: sorted(part) for name, part in parts.items()}


# The check: the parts against unittest's own discovery ---------------------------------------------------------------

def _tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _tests(item)
        else:
            yield item


def _ids(suite):
    return Counter(test.id() for test in _tests(suite))


def check(count, root=ROOT, parts=None):
    """(problems, tests in all, {part: tests}): the parts hold what ``unittest discover`` finds, each test once."""
    loader = unittest.TestLoader()
    whole = _ids(loader.discover(str(root / "tests"), top_level_dir=str(root)))
    problems = [f"A module didn't load:\n{error.strip()}" for error in loader.errors]
    parts = plan(count, modules(root)) if parts is None else parts
    placed = Counter(module for part in parts.values() for module in part)
    for module in modules(root):
        if placed[module] != 1:
            problems.append(f"{module} is in {placed[module]} parts, not in one.")
    problems.extend(f"{module} is in a part, but there is no such module." for module in placed
                    if module not in modules(root))
    split, each = Counter(), {}
    for name, part in parts.items():
        held = Counter()
        for module in part:
            held += _ids(unittest.TestLoader().loadTestsFromName(module))
        each[name] = held.total()
        split += held
    if not loader.errors:
        problems.extend(f"No part runs {test} ({number} missing)." for test, number in (whole - split).items())
        problems.extend(f"The parts run {test} too often ({number} more)." for test, number in (split - whole).items())
    return problems, whole.total(), each


# One part's run --------------------------------------------------------------------------------------------------------
# The child writes down each test as it starts and each failure as it happens, so a part that is cut off or crashes
# still names both.

class _Notes(unittest.TextTestResult):
    notes = None

    def note(self, **what):
        self.notes.write(json.dumps({"at": round(monotonic(), 3), **what}) + "\n")
        self.notes.flush()

    def startTest(self, test):
        self.note(start=test.id())
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        self.note(end=test.id())

    def bad(self, kind, test, error):
        self.note(bad=f"{kind}: {test}", text=self._exc_info_to_string(error, test) if error else "")

    def addError(self, test, err):
        super().addError(test, err)
        self.bad("ERROR", test, err)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.bad("FAIL", test, err)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self.bad("FAIL" if issubclass(err[0], test.failureException) else "ERROR", subtest, err)

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.bad("FAIL", test, None)

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.note(skip=str(test), reason=reason)


def _child(notes, limit, wanted):
    """Run the modules (in the child process) and write the notes."""
    import faulthandler
    sys.path[:] = [str(ROOT), *(path for path in sys.path if Path(path or ".").resolve() != Path(__file__).parent)]
    faulthandler.dump_traceback_later(max(1, limit - 10))   # where a part that is about to be cut off hangs
    with open(notes, "w", encoding="utf-8") as _Notes.notes:
        suite = unittest.TestLoader().loadTestsFromNames(wanted)
        _Notes.notes.write(json.dumps({"plan": [test.id() for test in _tests(suite)]}) + "\n")
        _Notes.notes.flush()
        result = unittest.TextTestRunner(resultclass=_Notes, warnings=None if sys.warnoptions else "default").run(suite)
        faulthandler.cancel_dump_traceback_later()
        _Notes.notes.write(json.dumps({"done": result.wasSuccessful()}) + "\n")
    return 0 if result.wasSuccessful() else 1


def _read(notes):
    try:
        lines = Path(notes).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            found.append(json.loads(line))
        except ValueError:
            pass   # the line it was writing when it was cut off
    return found


def _end(process):
    """End the part and the processes its tests started (only its own)."""
    import psutil
    try:
        family = psutil.Process(process.pid).children(recursive=True)
    except psutil.Error:
        family = []
    process.kill()
    for child in family:
        try:
            child.kill()
        except psutil.Error:
            pass
    process.wait()


def crash(text):
    """The faulthandler report of a run that crashed (from "Fatal Python error" or "Windows fatal exception")."""
    for marker in ("Windows fatal exception", "Fatal Python error"):
        at = text.find(marker)
        if at >= 0:
            return text[at:].strip()[:20000]
    return ""


def report(name, wanted, notes, output, code, took, limit):
    """(passed, words) of a part's run; ``code`` is None when it was cut off at its limit."""
    planned = next((note["plan"] for note in notes if "plan" in note), None)
    started = [note for note in notes if "start" in note]
    ended = {note["end"] for note in notes if "end" in note}
    failures = [f"{note['bad']}\n{note['text']}".strip() for note in notes if "bad" in note]
    done = any("done" in note for note in notes)
    skipped = Counter(note["reason"] for note in notes if "skip" in note)
    words = list(failures)
    if not done:
        open_test = next((note for note in reversed(started) if note["start"] not in ended), None)
        if planned is None:
            where = "while its modules were loading"
        elif open_test is not None:
            where = f"in {open_test['start']}"
        elif started:
            where = f"after {started[-1]['start']}, before the next test began"
        else:
            where = "before its first test"
        if code is None:
            if open_test is not None:
                ran = took - (open_test["at"] - next(note["at"] for note in notes if "at" in note))
                where += f" (which had run for up to {ran:.0f} s)"
            words.append(f"ERROR: part {name} timed out after {limit} s {where}; "
                         f"{len(planned or ()) - len(started)} of {len(planned or ())} tests hadn't begun")
            at = output.rfind("Timeout (")
            words.append(output[at:].strip()[:20000] if at >= 0 else _tail(output))
        else:
            words.append(f"ERROR: part {name} ended without finishing (exit code {code}) {where}")
            words.append(crash(output) or _tail(output))
    elif not failures:
        # A test skipped with its whole class or module never begins; any other that didn't is missing.
        whole = {match.group(1) for note in notes if "skip" in note
                 for match in [re.match(r"setUp(?:Class|Module) \((.+)\)$", note["skip"])] if match}
        missing = Counter(planned) - Counter(note["start"] for note in started)
        words.extend(f"ERROR: {test} was planned in part {name} but didn't run" for test in missing
                     if not any(test.startswith(held + ".") for held in whole))
        if code != 0 and not words:
            words.append(f"ERROR: part {name} ended with exit code {code} after its last test\n"
                         + (crash(output) or _tail(output)))
    line = f"part {name}: {len(wanted)} modules, {len(planned or ())} tests, {took:.0f} s"
    if skipped:
        line += f", {skipped.total()} skipped"
    slow = Counter()
    for one, after in zip(started, [*started[1:], None]):
        if after is not None:
            slow[".".join(one["start"].split(".")[:2])] += after["at"] - one["at"]
    if slow:
        line += "; longest: " + ", ".join(f"{module} {seconds:.0f} s" for module, seconds in slow.most_common(3))
    return not words, "\n\n".join([*words, line]) if words else line, len(planned or ())


def _tail(text, lines=12):
    return "\n".join(text.strip().splitlines()[-lines:])


def run_part(name, wanted, limit=LIMIT_S):
    """Run a part in a process of its own: (passed, words, tests)."""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    with tempfile.TemporaryDirectory(prefix="sharever-part-", ignore_cleanup_errors=True) as folder:
        notes, output = Path(folder) / "notes.jsonl", Path(folder) / "output.txt"
        began = monotonic()
        # Into a file, not a pipe: a process a test left behind would hold a pipe open after the part was ended.
        with open(output, "wb") as out:
            # -X faulthandler: a native crash prints every thread's Python stack instead of ending with no words.
            process = subprocess.Popen([sys.executable, "-X", "faulthandler", str(Path(__file__).resolve()), "--run",
                                        str(notes), str(limit), *wanted], cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                       stderr=subprocess.STDOUT)
            try:
                code = process.wait(limit)
            except subprocess.TimeoutExpired:
                code = None
            finally:
                if process.poll() is None:
                    _end(process)
        return report(name, wanted, _read(notes), output.read_text(encoding="utf-8", errors="replace"), code,
                      monotonic() - began, limit)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", type=int, metavar="N")
    parser.add_argument("--list", type=int, metavar="N")
    parser.add_argument("--run", nargs="+", metavar="WHAT", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.run:
        return _child(args.run[0], float(args.run[1]), args.run[2:])
    if args.list:
        for name, part in plan(args.list).items():
            print(f"{name}: {sum(SECONDS.get(_short(module), USUAL_S) for module in part)} s\n  " + "\n  ".join(part))
        return 0
    if args.check:
        sys.path.insert(0, str(ROOT))
        problems, total, each = check(args.check)
        print("\n".join(f"ERROR: {problem}" for problem in problems)
              or f"{total} tests in {len(modules())} modules, each in one part: "
              + ", ".join(f"{name} has {number}" for name, number in each.items()))
        return 1 if problems else 0
    parser.error("say what to do: --check N or --list N")


if __name__ == "__main__":
    sys.exit(main())
