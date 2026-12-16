"""The release gate: a Connect build ships only when every step here passes.

    python scripts/release_gate.py [--allow-no-go] [--leave-out tests.test_x ...]

Steps, in order (all run, so one report lists every problem):

1. Version: AGENT_VERSION matches the newest CHANGELOG entry.
2. Contract: the pinned sharever.app contract and the wire schemas (tests.test_contract_pin).
3. Python: the whole unittest suite, offscreen.
4. Go: ``go test ./...`` for Sharever Network's netd (read-only: it builds nothing that ships).
   Without a Go toolchain this step fails, unless --allow-no-go says to skip it (it is reported).

--leave-out runs the suite without the named test modules (and lists them as left out). Only the GitHub
checks use it, for the frame-timing tests: their budgets are measured on the 240 Hz PC, so on a shared runner
they run in a job of their own that only informs. A release is gated on the PC, with every module.

Exit code 0 when the gate passes, 1 otherwise.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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


def _crash(text):
    """The faulthandler report of a run that crashed (from "Fatal Python error" or "Windows fatal exception")."""
    for marker in ("Windows fatal exception", "Fatal Python error"):
        at = text.find(marker)
        if at >= 0:
            return text[at:].strip()[:20000]
    return ""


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


def python_tests(leave_out=()):
    if not leave_out:
        return _python(["discover", "-s", "tests", "-t", "."], "python", 1800)
    modules = sorted(f"tests.{path.stem}" for path in (ROOT / "tests").glob("test*.py"))
    unknown = sorted(set(leave_out) - set(modules))
    if unknown:
        return Result("python", "failed", "No such test modules to leave out: " + ", ".join(unknown))
    result = _python([module for module in modules if module not in leave_out], "python", 1800)
    note = "left out: " + ", ".join(sorted(leave_out))
    return Result(result.name, result.state, (result.detail + "\n" + note).strip())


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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--allow-no-go", action="store_true", help="skip netd's Go tests when Go isn't installed")
    parser.add_argument("--leave-out", nargs="*", default=(), metavar="MODULE",
                        help="test modules to leave out (the GitHub checks' frame-timing tests)")
    args = parser.parse_args(argv)
    results, passed = run([version_check, contract_tests, lambda: python_tests(tuple(args.leave_out)),
                           lambda: go_tests(allow_missing=args.allow_no_go)])
    for result in results:
        print(f"[{result.state.upper():7}] {result.name}")
        if result.detail and result.state != "passed":
            print("    " + result.detail.replace("\n", "\n    "))
    print("RELEASE GATE: " + ("PASSED" if passed else "FAILED"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
