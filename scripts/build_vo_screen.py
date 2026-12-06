#!/usr/bin/env python3
"""Build and check the VO screen, the Rust program in vo-screen/.

    python3 scripts/build_vo_screen.py build   the printers' binary, statically linked for aarch64-unknown-linux-musl,
                                              at vo-screen/target/aarch64-unknown-linux-musl/release/vo-screen, with
                                              the licenses of what it's built from beside it
    python3 scripts/build_vo_screen.py check   cargo fmt --check, cargo clippy -D warnings, and cargo test, on this
                                              computer (Linux or macOS)

Needs Rust from rustup with the target added: `rustup target add aarch64-unknown-linux-musl`. Linking uses the
rust-lld that comes with Rust, so no cross C toolchain is needed.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CRATE = REPO_ROOT / "vo-screen"
TARGET = "aarch64-unknown-linux-musl"
BINARY = CRATE / "target" / TARGET / "release" / "vo-screen"
LICENSES = BINARY.with_name("vo-screen-licenses.md")
LICENSE_FILES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENSE-MIT", "LICENSE-APACHE", "LICENSE-ZLIB",
                 "LICENSE-BSD", "COPYING", "NOTICE")


def cargo() -> str:
    found = shutil.which("cargo") or str(Path.home() / ".cargo/bin/cargo")
    if not Path(found).exists():
        raise SystemExit("Building the VO screen needs Rust: install it with rustup (https://rustup.rs), then "
                         f"`rustup target add {TARGET}`.")
    return found


def run(command: list[str], **kwargs) -> None:
    print("+ " + " ".join(command), file=sys.stderr, flush=True)
    result = subprocess.run(command, cwd=CRATE, **kwargs)
    if result.returncode != 0:
        raise SystemExit(f"{' '.join(command[:2])} failed with {result.returncode}")


def build() -> Path:
    rustup = shutil.which("rustup") or str(Path.home() / ".cargo/bin/rustup")
    if Path(rustup).exists():
        installed = subprocess.run([rustup, "target", "list", "--installed"], capture_output=True, text=True).stdout
        if TARGET not in installed.split():
            raise SystemExit(f"Add the printers' Rust target first: `rustup target add {TARGET}`.")
    env = {**os.environ, "RUSTFLAGS": "-C linker=rust-lld -C target-feature=+crt-static"}
    # Locked to Cargo.lock, so a bundle is built from the dependencies the checks ran with. stdout is the bundle
    # builder's list of archives, so cargo's output goes to stderr.
    run([cargo(), "build", "--release", "--locked", "--target", TARGET], env=env, stdout=sys.stderr)
    if not BINARY.is_file():
        raise SystemExit(f"cargo didn't produce {BINARY}")
    write_licenses()
    return BINARY


def write_licenses() -> None:
    """The license texts of every crate built into the binary, as the bundle carries them for the VO screen."""
    metadata = json.loads(subprocess.run([cargo(), "metadata", "--format-version", "1", "--locked",
                                          "--filter-platform", TARGET], cwd=CRATE, capture_output=True, text=True,
                                         check=True).stdout)
    built = {node["id"] for node in metadata["resolve"]["nodes"]}
    lines = ["# The VO screen's third-party code", "",
             "The VO screen is built from these Rust crates, with Montserrat (SIL Open Font License 1.1) and lucide "
             "icons (ISC) inside it. Their licenses follow.", ""]
    for package in sorted(metadata["packages"], key=lambda p: (p["name"], p["version"])):
        if package["id"] not in built or package["name"] == "vo-screen":
            continue
        lines.append(f"## {package['name']} {package['version']}")
        lines.append("")
        lines.append(f"License: {package.get('license') or 'see below'}")
        lines.append("")
        folder = Path(package["manifest_path"]).parent
        for name in LICENSE_FILES:
            path = folder / name
            if path.is_file():
                lines += ["```", path.read_text(encoding="utf-8", errors="replace").rstrip(), "```", ""]
    for name, path in (("Montserrat", REPO_ROOT / "LICENSES/Montserrat-OFL-1.1.txt"),
                       ("lucide", REPO_ROOT / "LICENSES/lucide-ISC.txt")):
        lines += [f"## {name}", "", "```", path.read_text(encoding="utf-8").rstrip(), "```", ""]
    LICENSES.write_text("\n".join(lines), encoding="utf-8")


def check() -> None:
    run([cargo(), "fmt", "--check"])
    run([cargo(), "clippy", "--locked", "--all-targets", "--", "-D", "warnings"])
    run([cargo(), "test", "--locked"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["build", "check"])
    args = parser.parse_args(argv)
    if args.what == "build":
        print(build())
    else:
        check()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
