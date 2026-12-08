#!/usr/bin/env python3
"""Run the G-code path checker and the installer's tests, one test module per worker process.

Every Klipper module under installer/klipper/extras/ needs a test of what it must and must not do on the printer;
one that no test module names fails the run.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import logging
import multiprocessing
import os
import re
import subprocess
import sys
import time
import traceback
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TESTS_ROOT = REPO_ROOT / "installer/tests"
REQUIREMENTS = TESTS_ROOT / "requirements.txt"
TEST_VENV = REPO_ROOT / "build/test-venv"
EXTRAS = REPO_ROOT / "installer/klipper/extras"
# How long each test module took last time, so the slowest start first.
DURATIONS = REPO_ROOT / "build/test-durations.json"
# A module that took this long last time runs a test at a time where its tests allow.
SPLIT_SECONDS = 10


def test_modules() -> list[str]:
    return sorted(
        ".".join(path.relative_to(REPO_ROOT).with_suffix("").parts)
        for path in TESTS_ROOT.glob("*/test_*.py")
    )


def untested_extras() -> list[str]:
    """Klipper modules (those Klipper loads with load_config) that no test module names."""
    tests = "\n".join(path.read_text(encoding="utf-8") for path in TESTS_ROOT.rglob("test_*.py"))
    return [path.name for path in sorted(EXTRAS.glob("*.py"))
            if re.search(r"^def load_config(?:_prefix)?\(", path.read_text(encoding="utf-8"), re.MULTILINE)
            and not re.search(rf"\b{re.escape(path.stem)}\b", tests)]


class _CurrentStderr(logging.StreamHandler):
    """Logs to whatever sys.stderr is now, so each test's log lines land in that test's captured output."""

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, value):
        pass


def run_module(module: str) -> tuple[str, int, bool, str, float]:
    """Run one module's tests. What passing tests print or log is dropped; a failing test's is in its report."""
    started = time.monotonic()
    module, tests, passed, report = _run_module(module)
    return module, tests, passed, report, time.monotonic() - started


def _run_module(module: str) -> tuple[str, int, bool, str]:
    root = logging.getLogger()
    if not any(isinstance(handler, _CurrentStderr) for handler in root.handlers):
        handler = _CurrentStderr()
        handler.setFormatter(logging.Formatter(logging.BASIC_FORMAT))
        root.addHandler(handler)
    stream = io.StringIO()
    try:
        suite = unittest.defaultTestLoader.loadTestsFromName(module)
    except Exception:  # a module that cannot be imported fails the run like a failing test
        return module, 0, False, traceback.format_exc()
    # unittest also copies a failing test's captured output to the real stdout and stderr; the report has it already.
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        result = unittest.TextTestRunner(stream=stream, verbosity=1, buffer=True).run(suite)
    return module, result.testsRun, result.wasSuccessful(), stream.getvalue()


def ensure_requirements(argv: list[str]) -> None:
    """Run under a Python with installer/tests/requirements.txt: this one, or build/test-venv, made on first use."""
    try:
        import greenlet  # noqa: F401
        import jinja2  # noqa: F401
        return
    except ImportError:
        pass
    python = TEST_VENV / "bin/python"
    if Path(sys.prefix).resolve() == TEST_VENV.resolve():
        raise SystemExit(f"{TEST_VENV} lacks {REQUIREMENTS.relative_to(REPO_ROOT)}; remove it and run again")
    if not python.exists():
        print(f"Setting up {TEST_VENV.relative_to(REPO_ROOT)} for the G-code flow tests", file=sys.stderr)
        subprocess.run([sys.executable, "-m", "venv", str(TEST_VENV)], check=True)
    if subprocess.run([str(python), "-c", "import greenlet, jinja2"], capture_output=True).returncode:
        subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                        "-r", str(REQUIREMENTS)], check=True)
    os.execv(str(python), [str(python), str(Path(__file__).resolve()), *argv])


def split(module: str) -> list[str]:
    """A module's tests, each to run on its own, or just the module when its tests share setup (setUpModule or a
    setUpClass, such as a listener on a fixed port) or it can't be imported here."""
    try:
        suite = unittest.defaultTestLoader.loadTestsFromName(module)
    except Exception:
        return [module]
    tests = []
    stack = [suite]
    while stack:
        for test in stack.pop():
            (stack if isinstance(test, unittest.TestSuite) else tests).append(test)
    shared = hasattr(sys.modules.get(module), "setUpModule") or any(
        type(test).setUpClass.__func__ is not unittest.TestCase.setUpClass.__func__ for test in tests)
    # By the module's own name for each class: the interface tests' classes are made in their harness.
    named = [(type(test).__name__, getattr(test, "_testMethodName", "")) for test in tests]
    module_object = sys.modules.get(module)
    if shared or not named or any(getattr(module_object, cls, None) is not type(test) or not hasattr(test, method)
                                  for test, (cls, method) in zip(tests, named)):
        return [module]
    return [f"{module}.{cls}.{method}" for cls, method in named]


def run_modules(modules: list[str], jobs: int, durations: Path = DURATIONS) -> list[tuple[str, int, bool, str, float]]:
    """Run each module in a worker process, the slowest last time first, so a slow one doesn't start last. A module
    that took SPLIT_SECONDS or more last time runs a test at a time, spread over the workers, where its tests allow
    (split). Print the failures and the slowest modules, and return each module's (name, tests run, passed, report,
    seconds), seconds summed over its tests. `durations` keeps the times between runs."""
    try:
        took_before = json.loads(durations.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        took_before = {}
    os.chdir(REPO_ROOT)
    units = [unit for module in modules
             for unit in (split(module) if took_before.get(module, 0) >= SPLIT_SECONDS else [module])]
    # A unit not timed before goes first, as it may be slow.
    units.sort(key=lambda unit: -took_before.get(unit, float("inf")))
    # Spawned workers exit as any Python process does, so tests' temporary folders, removed at exit, are removed.
    # Forked ones, Linux's default, exit without that.
    with ProcessPoolExecutor(max(1, jobs), mp_context=multiprocessing.get_context("spawn")) as pool:
        unit_results = list(pool.map(run_module, units))
    results = []
    for module in modules:
        parts = [result for result in unit_results if result[0] == module or result[0].startswith(module + ".")]
        results.append((module, sum(part[1] for part in parts), all(part[2] for part in parts),
                        "".join(part[3] for part in parts if not part[2]), sum(part[4] for part in parts)))
    with contextlib.suppress(OSError):
        durations.parent.mkdir(parents=True, exist_ok=True)
        # Earlier times of this run's modules and their tests; a removed module's go.
        kept = {name: seconds for name, seconds in took_before.items()
                if any(name == module or name.startswith(module + ".") for module in modules)}
        took = {**kept, **{result[0]: round(result[4], 2) for result in unit_results + results}}
        durations.write_text(json.dumps(took, indent=0, sort_keys=True), encoding="utf-8")
    for module, _, passed, output, _ in results:
        if not passed:
            print(f"{module}\n{output}", file=sys.stderr)
    slowest = sorted(unit_results, key=lambda result: -result[4])[:5]
    print(f"{len(units)} parts; slowest: " + ", ".join(
        f"{result[0].removeprefix('installer.tests.')} {result[4]:.0f} s" for result in slowest))
    return results


def main(argv: list[str] | None = None) -> int:
    ensure_requirements(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1,
                        help="worker processes (default: one per CPU)")
    args = parser.parse_args(argv)

    untested = untested_extras()
    if untested:
        print(f"No test names these Klipper modules in {EXTRAS.relative_to(REPO_ROOT)}: {', '.join(untested)}; "
              "add one under installer/tests/ for what each must and must not do on the printer", file=sys.stderr)
        return 1
    # The checkers run alongside the tests; their output prints after.
    checkers = [subprocess.Popen([sys.executable, str(REPO_ROOT / "scripts" / checker)], cwd=REPO_ROOT,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                for checker in ("check_gcode_paths.py", "check_print_disruption.py")]

    modules = test_modules()
    results = run_modules(modules, args.jobs)

    checker_failed = 0
    for checker in checkers:
        output, _ = checker.communicate()
        print(output, end="")
        checker_failed = checker_failed or checker.returncode
    failed = [result for result in results if not result[2]]
    tests = sum(result[1] for result in results)
    if failed:
        print(f"FAILED: {len(failed)} of {len(modules)} test modules ({tests} tests run)", file=sys.stderr)
        return 1
    if checker_failed:
        return checker_failed
    print(f"OK: {tests} tests in {len(modules)} modules")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
