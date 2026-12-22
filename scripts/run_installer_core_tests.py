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
import socket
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
INTERFACE_PORTS_ENV = "VO_SERVICES_TEST_PORTS"
INTERFACE_FIXED_PORTS = (7125, 7130, 7131, 7132, 7133, 7134, 7136, 7139, 8080)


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


def _worker_ports(port_sets) -> None:
    """Give each reused worker a disjoint set before it imports an interface test."""
    os.environ[INTERFACE_PORTS_ENV] = port_sets.get()


def _port_sets(count: int) -> list[str]:
    """Disjoint free port mappings for COUNT workers."""
    listeners = [socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                 for _ in range(count * len(INTERFACE_FIXED_PORTS))]
    try:
        for listener in listeners:
            listener.bind(("127.0.0.1", 0))
        moved = iter(listener.getsockname()[1] for listener in listeners)
        return [",".join(f"{fixed}={next(moved)}" for fixed in INTERFACE_FIXED_PORTS) for _ in range(count)]
    finally:
        for listener in listeners:
            listener.close()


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
    """A module's parts to run on their own: each test, or a whole class when its tests share setup (a setUpClass,
    such as a listener on a fixed port). Just the module when all its tests share setup (setUpModule) or it can't be
    imported here."""
    try:
        suite = unittest.defaultTestLoader.loadTestsFromName(module)
    except Exception:
        return [module]
    tests = []
    stack = [suite]
    while stack:
        for test in stack.pop():
            (stack if isinstance(test, unittest.TestSuite) else tests).append(test)
    # By the module's own name for each class: the interface tests' classes are made in their harness.
    named = [(type(test).__name__, getattr(test, "_testMethodName", "")) for test in tests]
    module_object = sys.modules.get(module)
    if hasattr(module_object, "setUpModule") or not named or any(
            getattr(module_object, cls, None) is not type(test) or not hasattr(test, method)
            for test, (cls, method) in zip(tests, named)):
        return [module]
    parts: list[str] = []
    for test, (cls, method) in zip(tests, named):
        shared = any(getattr(type(test), hook).__func__ is not getattr(unittest.TestCase, hook).__func__
                     for hook in ("setUpClass", "tearDownClass"))
        part = f"{module}.{cls}" if shared else f"{module}.{cls}.{method}"
        if part not in parts:
            parts.append(part)
    return parts


def plan(modules: list[str], took_before: dict[str, float], shards: int) -> dict[str, int]:
    """Each part to run, with the shard (1 to `shards`) that runs it. A module that took SPLIT_SECONDS or more last
    time is split into parts. Slowest first, each part goes to the shard with the least time so far, so the shards
    take about as long. Shards that plan from the same times plan alike, so together they run each part once."""
    parts = {module: split(module) if took_before.get(module, 0) >= SPLIT_SECONDS else [module] for module in modules}

    def estimate(part: str, module: str) -> float:
        if part in took_before:
            return took_before[part]
        # A part not timed before: its share of its module's time, or a slow test's.
        return took_before.get(module, SPLIT_SECONDS * len(parts[module])) / len(parts[module])

    estimates = {part: estimate(part, module) for module in modules for part in parts[module]}
    loads = [0.] * shards
    shard_of = {}
    for part in sorted(estimates, key=lambda part: (-estimates[part], part)):
        shard = loads.index(min(loads))
        loads[shard] += estimates[part]
        shard_of[part] = shard + 1
    return shard_of


def run_modules(modules: list[str], jobs: int, durations: Path = DURATIONS, shard: int = 1, shards: int = 1,
                plan_out: Path | None = None) -> list[tuple[str, int, bool, str, float]]:
    """Run this shard's parts of the modules (plan), each in a worker process, the slowest last time first, so a slow
    one doesn't start last. Print the failures and the slowest parts, and return each module this shard ran a part of
    as (name, tests run, passed, report, seconds), seconds summed over its parts. `durations` keeps the times between
    runs, and `plan_out` gets the whole plan, the same in every shard that planned alike."""
    try:
        took_before = json.loads(durations.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        took_before = {}
    os.chdir(REPO_ROOT)
    shard_of = plan(modules, took_before, shards)
    if plan_out is not None:
        plan_out.parent.mkdir(parents=True, exist_ok=True)
        plan_out.write_text(json.dumps(shard_of, indent=0, sort_keys=True), encoding="utf-8")
    # A part not timed before goes first, as it may be slow.
    units = sorted((part for part, part_shard in shard_of.items() if part_shard == shard),
                   key=lambda unit: (-took_before.get(unit, float("inf")), unit))
    # Spawned workers exit as any Python process does, so tests' temporary folders, removed at exit, are removed.
    # Forked ones, Linux's default, exit without that.
    workers = max(1, jobs)
    context = multiprocessing.get_context("spawn")
    port_sets = context.Queue()
    for ports in _port_sets(workers):
        port_sets.put(ports)
    with ProcessPoolExecutor(workers, mp_context=context, initializer=_worker_ports,
                             initargs=(port_sets,)) as pool:
        unit_results = list(pool.map(run_module, units))
    port_sets.close()
    results = []
    for module in modules:
        parts = [result for result in unit_results if result[0] == module or result[0].startswith(module + ".")]
        if parts:
            results.append((module, sum(part[1] for part in parts), all(part[2] for part in parts),
                            "".join(part[3] for part in parts if not part[2]), sum(part[4] for part in parts)))
    with contextlib.suppress(OSError):
        durations.parent.mkdir(parents=True, exist_ok=True)
        # Earlier times of this run's modules and their parts; a removed module's go.
        kept = {name: seconds for name, seconds in took_before.items()
                if any(name == module or name.startswith(module + ".") for module in modules)}
        took = {**kept, **{result[0]: round(result[4], 2) for result in unit_results}}
        # A module's time is its parts', this shard's from this run and the others' from before.
        for module in modules:
            module_parts = [part for part in shard_of if part == module or part.startswith(module + ".")]
            if any(part in took for part in module_parts) and all(part in took for part in module_parts):
                took[module] = round(sum(took[part] for part in module_parts), 2)
        durations.write_text(json.dumps(took, indent=0, sort_keys=True), encoding="utf-8")
    for module, _, passed, output, _ in results:
        if not passed:
            print(f"{module}\n{output}", file=sys.stderr)
    slowest = sorted(unit_results, key=lambda result: -result[4])[:5]
    print(f"{len(units)} parts" + (f" of {len(shard_of)} (shard {shard} of {shards})" if shards > 1 else "")
          + "; slowest: " + ", ".join(
              f"{result[0].removeprefix('installer.tests.')} {result[4]:.0f} s" for result in slowest))
    return results


def main(argv: list[str] | None = None) -> int:
    ensure_requirements(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1,
                        help="worker processes (default: one per CPU)")
    parser.add_argument("--shard", default="1/1", metavar="K/N",
                        help="run the Kth of N even shares of the tests, as CI's runners do (default: 1/1, all of them)")
    parser.add_argument("--plan-out", type=Path, metavar="FILE",
                        help="write which shard runs each part to FILE; shards that wrote the same file ran every part")
    args = parser.parse_args(argv)
    try:
        shard, shards = (int(number) for number in args.shard.split("/"))
    except ValueError:
        parser.error("--shard takes K/N, such as 2/3")
    if not 1 <= shard <= shards:
        parser.error("--shard K/N needs 1 <= K <= N")

    # The first shard runs the checks that don't split.
    untested = untested_extras() if shard == 1 else []
    if untested:
        print(f"No test names these Klipper modules in {EXTRAS.relative_to(REPO_ROOT)}: {', '.join(untested)}; "
              "add one under installer/tests/ for what each must and must not do on the printer", file=sys.stderr)
        return 1
    # The checkers run alongside the tests; their output prints after.
    checkers = [subprocess.Popen([sys.executable, str(REPO_ROOT / "scripts" / checker)], cwd=REPO_ROOT,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                for checker in ("check_gcode_paths.py",) if shard == 1]

    modules = test_modules()
    results = run_modules(modules, args.jobs, shard=shard, shards=shards, plan_out=args.plan_out)

    checker_failed = 0
    for checker in checkers:
        output, _ = checker.communicate()
        print(output, end="")
        checker_failed = checker_failed or checker.returncode
    failed = [result for result in results if not result[2]]
    tests = sum(result[1] for result in results)
    if failed:
        print(f"FAILED: {len(failed)} of {len(results)} test modules ({tests} tests run)", file=sys.stderr)
        return 1
    if checker_failed:
        return checker_failed
    print(f"OK: {tests} tests in {len(results)} modules")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
