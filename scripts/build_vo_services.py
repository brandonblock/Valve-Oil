#!/usr/bin/env python3
"""Build vo-services, Valve Oil's services' program, for the printers and check it against the committed build.

The printers run `installer/system/vo_services/vo-services`, a static aarch64-unknown-linux-musl program built from
`rust/`, which also builds in two files from elsewhere in the checkout, `scripts/fonts/Montserrat-VF.ttf` and
`ui/public/favicon.svg`, for the VO screen. This script builds it in Rust's Alpine image for arm64, pinned by digest, whose toolchain is the one
`rust/rust-toolchain.toml` names and whose native target is the printers'. The image's gcc and musl build C
dependencies for the same target, and the script adds cmake and make at pinned versions for those built with CMake,
such as libjpeg-turbo, in a local image named for its recipe. The build is `--locked`, in a fresh target directory,
with fixed paths inside the container, so the same source gives the same bytes. With `--install` it copies the build
over the committed one; without, it fails when the two differ.

Docker runs the arm64 image natively on an Apple silicon Mac or an arm64 Linux runner, and through emulation
elsewhere. Crate downloads are kept in ~/.cache/valve-oil/cargo (`VO_CACHE_DIR` moves it).

Since the same source gives the same bytes, each build's digest is kept in ~/.cache/valve-oil/vo-services-builds/
under a hash of what it was built from: rust/'s files, the two files from outside it, and this script. A check of
source already built here compares with that digest without building again; `--rebuild` builds anyway. CI keeps
the digests its own runs built (.github/workflows/check-changed.yml), so it builds only source it hasn't built.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.vo_cache import cache_dir  # noqa: E402

WORKSPACE = REPO_ROOT / "rust"
PROGRAM = REPO_ROOT / "installer/system/vo_services/vo-services"
TARGET = "aarch64-unknown-linux-musl"
# rust:1.97.1-alpine for linux/arm64 (Alpine 3.24), whose rustc runs as aarch64-unknown-linux-musl.
BUILD_IMAGE = "rust:1.97.1-alpine@sha256:58cc31b637500a7e9098d1592f698a79de86c4b8ffa523195e069399ed06cda3"
TOOLCHAIN = "1.97.1"
# What C dependencies build with, besides the image's gcc 15.2.0, binutils 2.45.1, and musl 1.2.6: Alpine 3.24's
# packages at these versions. Alpine keeps one version of each in a release's repository, so a newer one there fails
# this build until it is pinned here; it never changes a build silently.
BUILD_PACKAGES = ("cmake=4.2.3-r0", "make=4.4.1-r4")
# What the VO screen builds in from outside rust/.
OUTSIDE_SOURCES = ("scripts/fonts/Montserrat-VF.ttf", "ui/public/favicon.svg")
DOCKERFILE = f"""FROM {BUILD_IMAGE}
RUN apk add --no-cache {' '.join(BUILD_PACKAGES)}
"""

BUILD_SCRIPT = r"""
set -eu
cd /repo/rust
cargo build --release --locked --target "$TARGET" -p "$PACKAGE"
cp "$CARGO_TARGET_DIR/$TARGET/release/$PACKAGE" "/out/$PACKAGE"
"""


def source_key(repo: Path = REPO_ROOT) -> str:
    """A hash of every file the build reads: rust/'s files git doesn't ignore, the two from outside it, and this
    script, which names the image and how it builds."""
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "rust"],
                            cwd=repo, check=True, capture_output=True).stdout.decode().split("\0")
    names = sorted({*filter(None, listed), *OUTSIDE_SOURCES, str(Path(__file__).resolve().relative_to(repo))})
    digest = hashlib.sha256()
    for name in names:
        path = repo / name
        if not path.is_file():  # deleted in the working tree
            continue
        digest.update(name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pinned_toolchain() -> str:
    match = re.search(r'^channel = "([^"]+)"', (WORKSPACE / "rust-toolchain.toml").read_text(), re.MULTILINE)
    return match.group(1) if match else ""


def build_image() -> str:
    """The local build image, named for its recipe, built when it isn't there yet."""
    tag = f"valve-oil/vo-services-build:{hashlib.sha256(DOCKERFILE.encode()).hexdigest()[:16]}"
    present = subprocess.run(["docker", "image", "inspect", tag], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if present.returncode != 0:
        subprocess.run(["docker", "build", "--platform", "linux/arm64", "--tag", tag, "-"], input=DOCKERFILE.encode(),
                       check=True)
    return tag


def build(output_dir: Path, repo: Path = REPO_ROOT, package: str = "vo-services") -> Path:
    """Build the program into output_dir and return its path."""
    if shutil.which("docker") is None:
        raise SystemExit("docker is required")
    if pinned_toolchain() != TOOLCHAIN:
        raise SystemExit(f"rust/rust-toolchain.toml names {pinned_toolchain()}, but the build image carries {TOOLCHAIN}")
    image = build_image()
    cargo_home = cache_dir("cargo")
    cargo_home.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    rustflags = " ".join((
        "--remap-path-prefix=/repo/rust=rust",
        "--remap-path-prefix=/cargo=cargo",
        "--remap-path-prefix=/tmp/target=target",
    ))
    subprocess.run(
        [
            "docker", "run", "--rm", "--platform", "linux/arm64",
            "--user", f"{os.getuid()}:{os.getgid()}",
            # The checkout, read-only, for the files the VO screen builds in from outside rust/.
            "-v", f"{repo}:/repo:ro",
            "-v", f"{cargo_home}:/cargo",
            "-v", f"{output_dir.resolve()}:/out",
            "-e", "CARGO_HOME=/cargo",
            "-e", "CARGO_TARGET_DIR=/tmp/target",
            "-e", "HOME=/tmp",
            # The image's toolchain, without the components rust-toolchain.toml asks for on the host.
            "-e", f"RUSTUP_TOOLCHAIN={TOOLCHAIN}",
            "-e", f"TARGET={TARGET}",
            "-e", f"PACKAGE={package}",
            "-e", f"CARGO_TARGET_{TARGET.upper().replace('-', '_')}_RUSTFLAGS={rustflags}",
            "-e", "SOURCE_DATE_EPOCH=1764979200",
            "-e", "CARGO_INCREMENTAL=0",
            "-e", "CARGO_TERM_COLOR=never",
            image, "sh", "-c", BUILD_SCRIPT,
        ],
        check=True,
    )
    return output_dir / package


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--install", action="store_true",
                        help=f"copy the build to {PROGRAM.relative_to(REPO_ROOT)} instead of comparing with it")
    parser.add_argument("--output-dir", type=Path, help="keep the build here (default: a temporary directory)")
    parser.add_argument("--rebuild", action="store_true", help="build even when this source was built here before")
    args = parser.parse_args(argv)
    key = source_key()
    built_before = cache_dir("vo-services-builds") / key
    if not (args.install or args.output_dir or args.rebuild) and built_before.is_file():
        digest = built_before.read_text().strip()
        print(f"vo-services {digest} (built from this source before; --rebuild builds it again)")
        return compare(digest)
    with tempfile.TemporaryDirectory(prefix="vo-services-build-") as temporary:
        built = build(args.output_dir or Path(temporary))
        digest = sha256(built)
        print(f"vo-services {digest} ({built.stat().st_size} bytes)")
        built_before.parent.mkdir(parents=True, exist_ok=True)
        built_before.write_text(digest + "\n")
        if args.install:
            PROGRAM.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(built, PROGRAM)
            return 0
    return compare(digest)


def compare(digest: str) -> int:
    """0 when the committed program is the build with this digest."""
    if not PROGRAM.is_file():
        print(f"{PROGRAM.relative_to(REPO_ROOT)} is missing; run scripts/build_vo_services.py --install.",
              file=sys.stderr)
        return 1
    if sha256(PROGRAM) != digest:
        print(f"{PROGRAM.relative_to(REPO_ROOT)} ({sha256(PROGRAM)}) is not the build of rust/; "
              "run scripts/build_vo_services.py --install and commit it.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
