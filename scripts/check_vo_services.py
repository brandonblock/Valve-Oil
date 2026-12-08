#!/usr/bin/env python3
"""The `rust` check of vo-services' source, its interface tests, its license notices, and its committed build.

1. `cargo fmt --check`, `cargo clippy -D warnings`, and `cargo test` in rust/, on this machine's toolchain, which
   rust/rust-toolchain.toml pins.
2. The interface tests in installer/tests/interface/ against a build of the program for this machine, one test module
   per worker process.
3. scripts/rust_licenses.py --check.
4. scripts/build_vo_services.py, which builds the printers' program in its pinned container and fails when the
   committed installer/system/vo_services/vo-services isn't that build, as after a source change without a rebuild.
   It runs alongside the rest, from the start, and prints when they're done.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = REPO_ROOT / "rust"
INTERFACE_TESTS = REPO_ROOT / "installer/tests/interface"
PROGRAM_ENV = "VO_SERVICES_BIN"


def step(name: str, command: list[str], *, cwd: Path = REPO_ROOT, env: dict[str, str] | None = None) -> bool:
    print(f"-- {name}: {' '.join(command)}", flush=True)
    result = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL)
    if result.returncode:
        print(f"-- {name} failed", flush=True)
    return result.returncode == 0


def interface_tests(program: Path, jobs: int) -> bool:
    """Run each interface test module in a worker process of its own, as scripts/run_installer_core_tests.py does."""
    sys.path.insert(0, str(REPO_ROOT))
    from scripts.run_installer_core_tests import run_modules

    modules = sorted(".".join(path.relative_to(REPO_ROOT).with_suffix("").parts)
                     for path in INTERFACE_TESTS.glob("test_*.py"))
    print(f"-- interface tests: {len(modules)} modules, {jobs} at a time", flush=True)
    os.environ[PROGRAM_ENV] = str(program)  # spawned workers inherit it
    results = run_modules(modules, jobs, REPO_ROOT / "build/interface-test-durations.json")
    failed = [result for result in results if not result[2]]
    tests = sum(result[1] for result in results)
    print(f"-- interface tests: {len(results) - len(failed)} of {len(results)} modules passed ({tests} tests)",
          flush=True)
    return not failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1,
                        help="interface test modules to run at once (default: one per CPU)")
    args = parser.parse_args(argv)

    # The container build shares nothing with the host's cargo, so it runs from the start; its output, captured,
    # prints at the end.
    reproducible: dict[str, object] = {}

    def build_in_container() -> None:
        result = subprocess.run([sys.executable, "scripts/build_vo_services.py"], cwd=REPO_ROOT,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        reproducible.update(returncode=result.returncode, output=result.stdout)

    container = threading.Thread(target=build_in_container)
    container.start()

    cargo = ["cargo"]
    failed = []
    for name, command in (
        ("format", [*cargo, "fmt", "--all", "--check"]),
        ("clippy", [*cargo, "clippy", "--workspace", "--all-targets", "--locked", "--", "-D", "warnings"]),
        ("unit tests", [*cargo, "test", "--workspace", "--locked"]),
        ("host build", [*cargo, "build", "--locked", "-p", "vo-services"]),
    ):
        if not step(name, command, cwd=WORKSPACE):
            failed.append(name)
    if "host build" not in failed:
        if not interface_tests(WORKSPACE / "target/debug/vo-services", args.jobs):
            failed.append("interface tests")
    if not step("license notices", [sys.executable, "scripts/rust_licenses.py", "--check"]):
        failed.append("license notices")

    container.join()
    print("-- reproducible build: scripts/build_vo_services.py", flush=True)
    print(reproducible["output"], end="", flush=True)
    if reproducible["returncode"]:
        print("-- reproducible build failed", flush=True)
        failed.append("reproducible build")
    if failed:
        print(f"Failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
