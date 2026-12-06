#!/usr/bin/env python3
"""The `rust` check of vo-services' source, its interface tests, its license notices, and its committed build.

1. `cargo fmt --check`, `cargo clippy -D warnings`, and `cargo test` in rust/, on this machine's toolchain, which
   rust/rust-toolchain.toml pins.
2. The interface tests in installer/tests/interface/ against a build of the program for this machine, and against
   the Python files of the services not yet moved.
3. scripts/rust_licenses.py --check.
4. scripts/build_vo_services.py, which builds the printers' program in its pinned container and fails when the
   committed installer/system/vo_services/vo-services isn't that build, as after a source change without a rebuild.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = REPO_ROOT / "rust"


def step(name: str, command: list[str], *, cwd: Path = REPO_ROOT, env: dict[str, str] | None = None) -> bool:
    print(f"-- {name}: {' '.join(command)}", flush=True)
    result = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL)
    if result.returncode:
        print(f"-- {name} failed", flush=True)
    return result.returncode == 0


def main() -> int:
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
        env = {**os.environ, "VO_SERVICES_BIN": str(WORKSPACE / "target/debug/vo-services")}
        if not step("interface tests", [sys.executable, "-m", "unittest", "discover", "-s",
                                        "installer/tests/interface", "-t", ".", "-p", "test_*.py"], env=env):
            failed.append("interface tests")
    if not step("license notices", [sys.executable, "scripts/rust_licenses.py", "--check"]):
        failed.append("license notices")
    if not step("reproducible build", [sys.executable, "scripts/build_vo_services.py"]):
        failed.append("reproducible build")
    if failed:
        print(f"Failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
