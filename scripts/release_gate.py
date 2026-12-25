"""The release gate: a Connect build ships only when every step here passes.

    python scripts/release_gate.py [--allow-no-go] [--parts 3]

Steps, in order (all run, so one report lists every problem):

1. Version: AGENT_VERSION matches the newest CHANGELOG entry.
2. Contract: the pinned sharever.app contract and the wire schemas (tests.test_contract_pin).
3. Parts: every test module and every test is in exactly one part (scripts/suite_parts.py).
4. Python: the whole unittest suite, offscreen, in parts. "1/3" to "3/3" run side by side; then "alone" and
   "frames", the modules that measure time, one after the other with nothing beside them.
5. Go: ``go test ./...`` for Sharever Network's netd (read-only: it builds nothing that ships).
   Without a Go toolchain this step fails, unless --allow-no-go says to skip it (it is reported).

On GitHub each part is a job of its own, so none has another beside it:

    python scripts/release_gate.py --part 2/6         only that part (also "alone" and "frames")
    python scripts/release_gate.py --rest --parts 6   the other steps

There each problem also becomes an annotation, which anyone can read without signing in (--inform: as a warning).

Exit code 0 when the gate passes, 1 otherwise.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import suite_parts  # noqa: E402
from suite_parts import crash as _crash  # noqa: E402


@dataclass(frozen=True)
class Result:
    name: str
    state: str   # passed, failed or skipped
    detail: str


def _tail(text, lines=12):
    return "\n".join(text.strip().splitlines()[-lines:])


def _python(args, name, timeout):
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    try:
        # -X faulthandler: a native crash (access violation) prints every thread's Python stack instead of
        # ending the run with no words.
        done = subprocess.run([sys.executable, "-X", "faulthandler", "-m", "unittest", *args], cwd=ROOT, env=env,
                              capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return Result(name, "failed", f"timed out after {timeout} s")
    if done.returncode == 0:
        return Result(name, "passed", _tail(done.stderr))
    crash = _crash(done.stderr)
    if crash:
        return Result(name, "failed", crash)
    return Result(name, "failed", _failures(done.stderr) or _tail(done.stderr))


def _failures(text):
    """Every FAIL and ERROR block of a unittest run (name and traceback), then its summary: not only the first."""
    lines = text.splitlines()
    blocks, current = [], None
    for line in lines:
        if line.startswith(("FAIL: ", "ERROR: ")) or line.startswith("=" * 20):
            if current:
                blocks.append(current)
            current = [line] if line.startswith(("FAIL: ", "ERROR: ")) else None
        elif line.startswith("-" * 20) and current and len(current) > 2:
            blocks.append(current)
            current = None
        elif current is not None:
            current.append(line)
    if current:
        blocks.append(current)
    if not blocks:
        return ""
    summary = [line for line in lines if line.startswith(("Ran ", "FAILED", "OK"))]
    return "\n\n".join("\n".join(block).strip() for block in blocks) + "\n\n" + "\n".join(summary)


def version_check(version=None, changelog=None):
    if version is None:
        text = (ROOT / "sharever_connect" / "device_protocol.py").read_text(encoding="utf-8")
        version = re.search(r'^AGENT_VERSION = "([^"]+)"', text, re.M).group(1)
    if changelog is None:
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    newest = re.search(r"^## (\S+)", changelog, re.M)
    newest = newest.group(1) if newest else None
    if newest == version:
        return Result("version", "passed", version)
    return Result("version", "failed", f"AGENT_VERSION is {version}, the newest CHANGELOG entry is {newest}")


def contract_tests():
    return _python(["tests.test_contract_pin"], "contract", 300)


def parts_check(count):
    """The parts hold what unittest's discovery finds, each test once (in a process of its own: it loads them all)."""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
    try:
        done = subprocess.run([sys.executable, str(ROOT / "scripts" / "suite_parts.py"), "--check", str(count)], cwd=ROOT,
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=300)
    except subprocess.TimeoutExpired:
        return Result("parts", "failed", "timed out after 300 s")
    if done.returncode == 0:
        return Result("parts", "passed", _tail(done.stdout, 1))
    return Result("parts", "failed", (done.stdout.strip() + "\n" + _tail(done.stderr)).strip())


def python_part(name, run_part=suite_parts.run_part):
    count = int(name.partition("/")[2] or 1)
    parts = suite_parts.plan(count)
    if name not in parts:
        return Result("python", "failed", f"There is no part {name}.")
    passed, words, _tests = run_part(name, parts[name])
    return Result("python", "passed" if passed else "failed", words)


def python_tests(count, run_part=suite_parts.run_part):
    """The whole suite: ``count`` parts side by side, then the modules that measure time, with nothing beside them."""
    parts = suite_parts.plan(count)
    beside, after = suite_parts.names(count)[:count], suite_parts.names(count)[count:]
    with ThreadPoolExecutor(count) as pool:
        results = list(pool.map(lambda name: run_part(name, parts[name]), beside))
    results.extend(run_part(name, parts[name]) for name in after)
    total = f"{sum(tests for _, _, tests in results)} tests in {sum(map(len, parts.values()))} modules"
    # The parts that failed last, so the end of the output says what is wrong.
    ordered = sorted(results, key=lambda result: not result[0])
    words = "\n\n".join(words for _, words, _ in ordered) if any(not passed for passed, _, _ in results) \
        else "\n".join(words for _, words, _ in results)
    return Result("python", "passed" if all(passed for passed, _, _ in results) else "failed", f"{total}\n{words}")


def go_tests(*, find=shutil.which, allow_missing=False):
    go = find("go")
    if go is None:
        state = "skipped" if allow_missing else "failed"
        return Result("go", state, "No Go toolchain on this PC: netd's tests didn't run.")
    try:
        done = subprocess.run([go, "test", "./..."], cwd=ROOT / "sharever_network" / "netd", capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=1200)
    except subprocess.TimeoutExpired:
        return Result("go", "failed", "timed out")
    return Result("go", "passed" if done.returncode == 0 else "failed", _tail(done.stdout + done.stderr))


def run(steps):
    """Run every step; (results, passed). Skipped steps don't fail the gate (they are listed)."""
    results = [step() for step in steps]
    return results, all(result.state != "failed" for result in results)


def annotation(result, kind="error"):
    """GitHub's annotation for a failed step: each failure's name and reason, all in one (it shows ten at most)."""
    wanted = re.compile(r"\s*(FAIL|ERROR): |\s*\w*(Error|Exception): |.*timed out after")
    lines = [line.strip() for line in result.detail.splitlines() if wanted.match(line)] or [_tail(result.detail)]
    text = "\n".join([f"[{result.state.upper()}] {result.name}", *lines[:300]])
    for char, code in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A")):
        text = text.replace(char, code)
    return f"::{kind} title=Release gate::{text}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--allow-no-go", action="store_true", help="skip netd's Go tests when Go isn't installed")
    parser.add_argument("--parts", type=int, default=3, metavar="N", help="how many parts run side by side (3)")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--part", metavar="NAME", help='run only this part of the Python tests: "2/6", "alone" or "frames"')
    only.add_argument("--rest", action="store_true", help="run every step but the Python tests")
    parser.add_argument("--inform", action="store_true", help="GitHub: annotate as a warning")
    args = parser.parse_args(argv)
    if args.parts < 1:
        parser.error("--parts is 1 or more")
    if args.part:
        steps = [lambda: python_part(args.part)]
    else:
        steps = [version_check, contract_tests, lambda: parts_check(args.parts)]
        steps += [] if args.rest else [lambda: python_tests(args.parts)]
        steps += [lambda: go_tests(allow_missing=args.allow_no_go)]
    results, passed = run(steps)
    for result in results:
        print(f"[{result.state.upper():7}] {result.name}")
        if result.detail and (result.state != "passed" or result.name in ("parts", "python")):
            print("    " + result.detail.replace("\n", "\n    "))
        if result.state == "failed" and os.environ.get("GITHUB_ACTIONS") == "true":
            print(annotation(result, "warning" if args.inform else "error"))
    what = f"PART {args.part}" if args.part else "THE STEPS BESIDE THE PYTHON TESTS" if args.rest else "RELEASE GATE"
    print(f"{what}: " + ("PASSED" if passed else "FAILED"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
