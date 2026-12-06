#!/usr/bin/env python3
"""Write the license notices of the Rust crates vo-services is built from, from rust/Cargo.lock.

The crates are the third-party ones the workspace's crates use, for the printers' target, without development and
build-only dependencies, which aren't in the program. Their license texts go in LICENSES/vo-services-crates.txt and a
table of them in THIRD_PARTY_NOTICES.md between this script's markers. `--check` fails when either is out of date.
Needs cargo with the crates fetched (cargo fetches them when they aren't).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = REPO_ROOT / "rust"
TARGET = "aarch64-unknown-linux-musl"
LICENSE_TEXTS = REPO_ROOT / "LICENSES/vo-services-crates.txt"
NOTICES = REPO_ROOT / "THIRD_PARTY_NOTICES.md"
BEGIN = "<!-- rust-crates:begin (scripts/rust_licenses.py writes this section) -->"
END = "<!-- rust-crates:end -->"
LICENSE_FILE = re.compile(r"^(licen[cs]e|copying|notice|unlicense)", re.IGNORECASE)
# A crate that ships no license file of its own, and the crate from the same repository and license whose files apply.
LICENSE_FROM = {"turbojpeg-sys": "turbojpeg"}
# A crate that builds a bundled C library into the program, and that library's license files, which apply too.
BUNDLED_LICENSES = {"turbojpeg-sys": ("libjpeg-turbo/LICENSE.md", "libjpeg-turbo/README.ijg")}


def crates() -> list[dict]:
    # cargo tree resolves features as a build for the target does, so it lists only what the program links.
    linked = set(subprocess.run(
        ["cargo", "tree", "--workspace", "--locked", "--target", TARGET, "--edges", "normal", "--prefix", "none",
         "--format", "{p}"],
        cwd=WORKSPACE, check=True, capture_output=True, text=True).stdout.split("\n"))
    linked = {tuple(line.split()[:2]) for line in linked if line.strip() and "(/" not in line and "(*)" not in line}
    metadata = json.loads(subprocess.run(
        ["cargo", "metadata", "--format-version", "1", "--locked", "--filter-platform", TARGET],
        cwd=WORKSPACE, check=True, capture_output=True, text=True).stdout)
    found = [package for package in metadata["packages"]
             if (package["name"], f"v{package['version']}") in linked and package.get("source")]
    return sorted(found, key=lambda package: (package["name"], package["version"]))


def license_files(package: dict, packages: list[dict]) -> list[Path]:
    source = package
    if package["name"] in LICENSE_FROM:
        source = next(other for other in packages if other["name"] == LICENSE_FROM[package["name"]])
    folder = Path(source["manifest_path"]).parent
    files = sorted(path for path in folder.iterdir() if path.is_file() and LICENSE_FILE.match(path.name))
    bundled = Path(package["manifest_path"]).parent
    return files + [bundled / name for name in BUNDLED_LICENSES.get(package["name"], ())]


def texts(packages: list[dict]) -> str:
    parts = [
        "The license texts of the Rust crates vo-services (installer/system/vo_services/) is built from, as each crate\n"
        "ships them. Written by scripts/rust_licenses.py from rust/Cargo.lock.\n",
    ]
    for package in packages:
        files = license_files(package, packages)
        if not files:
            raise SystemExit(f"{package['name']} {package['version']} ships no license file")
        for path in files:
            body = path.read_text(encoding="utf-8", errors="replace").strip("\n")
            name = path.relative_to(Path(package["manifest_path"]).parent).as_posix() if path.is_relative_to(
                Path(package["manifest_path"]).parent) else f"{path.parent.name}/{path.name}"
            parts.append(f"\n{'=' * 100}\n{package['name']} {package['version']} ({package['license']}): {name}\n"
                         f"{'=' * 100}\n\n{body}\n")
    return "".join(parts)


def section(packages: list[dict]) -> str:
    rows = "\n".join(
        f"| {package['name']} | {package['version']} | {package['license']} | <{package.get('repository') or ''}> |"
        for package in packages)
    return (f"{BEGIN}\n"
            "| Crate | Version | License | Source |\n|---|---|---|---|\n"
            f"{rows}\n{END}")


def notices(current: str, packages: list[dict]) -> str:
    start, end = current.find(BEGIN), current.find(END)
    if start < 0 or end < start:
        raise SystemExit(f"THIRD_PARTY_NOTICES.md lacks the {BEGIN} and {END} markers")
    return current[:start] + section(packages) + current[end + len(END):]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail when the notices are out of date")
    args = parser.parse_args(argv)
    packages = crates()
    wanted = {LICENSE_TEXTS: texts(packages), NOTICES: notices(NOTICES.read_text(encoding="utf-8"), packages)}
    stale = [path for path, text in wanted.items() if not path.is_file() or path.read_text(encoding="utf-8") != text]
    if args.check:
        for path in stale:
            print(f"{path.relative_to(REPO_ROOT)} is out of date with rust/Cargo.lock; run scripts/rust_licenses.py.",
                  file=sys.stderr)
        return 1 if stale else 0
    for path in stale:
        path.write_text(wanted[path], encoding="utf-8")
        print(f"wrote {path.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
