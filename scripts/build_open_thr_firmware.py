#!/usr/bin/env python3
"""Build the open toolhead board (THR) firmware from Klipper's source.

The image is committed as firmware/thr-open/<version>.bin, which the bundle carries. The script fetches Klipper at KLIPPER_COMMIT,
applies firmware/thr-open/klipper.patch, adds qidi_thr.c, and builds with thr.config in a Debian bullseye container
with pinned packages. The image's version is a tag on a commit with a fixed author and date, so the same sources always
give the same bytes. The script fails unless the image is the one the THR manifests in firmware/ name.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE = REPO_ROOT / "firmware/thr-open"
KLIPPER_REPOSITORY = "https://github.com/Klipper3d/klipper"
KLIPPER_COMMIT = "ca815f52c8420225f93f90698768a5c4714654a9"  # The commit QIDI's Klipper is built on
# One manifest for each QIDI image a printer can go back to; all of them name this one image.
MANIFESTS = tuple(sorted((REPO_ROOT / "firmware").glob("thr-*.json")))
BUILD_IMAGE = "debian:bullseye@sha256:6f519a81440354a85eb592c5f32109ab80605f6b892455983a6f618bf87fabe9"
SNAPSHOT = "20240201T000000Z"
PACKAGES = (
    "gcc-arm-none-eabi=15:8-2019-q3-1+b1",
    "binutils-arm-none-eabi=2.35.2-2+14+b2",
    "libnewlib-arm-none-eabi=3.3.0-1",
    "libnewlib-dev=3.3.0-1",
    "make=4.3-4.1",
    "python3=3.9.2-3",
    "git=1:2.30.2-1+deb11u2",
    "perl-base=5.32.1-4+deb11u2",  # git needs the perl this one matches
)

BUILD_SCRIPT = r"""
set -eu
rm -f /etc/apt/sources.list.d/*
echo "deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/$SNAPSHOT bullseye main" \
    > /etc/apt/sources.list
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades --no-install-recommends \
    $PACKAGES >/dev/null
# Klipper calls these two without the prefix, and the packages have only the ARM ones.
for tool in cpp readelf; do ln -s "/usr/bin/arm-none-eabi-$tool" "/usr/local/bin/$tool"; done
cp -R /klipper /build
cd /build
git init -q
git apply /source/klipper.patch
cp /source/qidi_thr.c src/
export GIT_AUTHOR_NAME=build GIT_AUTHOR_EMAIL=build@localhost GIT_AUTHOR_DATE="2026-01-01T00:00:00Z"
export GIT_COMMITTER_NAME=build GIT_COMMITTER_EMAIL=build@localhost GIT_COMMITTER_DATE="2026-01-01T00:00:00Z"
git config core.abbrev 12
git add -A
git commit -q -m "$VERSION"
git tag "$VERSION"
cp /source/thr.config .config
make olddefconfig >/dev/null
while read -r line; do grep -qx "$line" .config || { echo "Klipper dropped $line" >&2; exit 1; }; done \
    < /source/thr.config
make
cp out/klipper.bin out/klipper.elf out/klipper.dict /out/
arm-none-eabi-size out/klipper.elf
"""


def pinned_image() -> dict:
    """The version, size, and SHA-256 every manifest names for the image."""
    images = [json.loads(path.read_text(encoding="utf-8"))["thr"] for path in MANIFESTS]
    pinned, *others = [{key: image["patched_" + key] for key in ("version", "size", "sha256")} for image in images]
    if any(other != pinned for other in others):
        raise SystemExit("The THR manifests in firmware/ name different images.")
    return pinned


def build(output_dir: Path, version: str) -> Path:
    output_dir.mkdir(parents=True)
    klipper = output_dir / "klipper"
    git = ("git", "-C", str(klipper))
    subprocess.run(["git", "init", "-q", str(klipper)], check=True)
    subprocess.run([*git, "fetch", "-q", "--depth", "1", KLIPPER_REPOSITORY, KLIPPER_COMMIT], check=True)
    subprocess.run([*git, "-c", "core.autocrlf=false", "checkout", "-q", "FETCH_HEAD"], check=True)
    shutil.rmtree(klipper / ".git")
    subprocess.run(
        [
            "docker", "run", "--rm", "--platform", "linux/arm64",
            "-v", f"{klipper.resolve()}:/klipper:ro",
            "-v", f"{SOURCE}:/source:ro",
            "-v", f"{output_dir.resolve()}:/out",
            "-e", f"SNAPSHOT={SNAPSHOT}",
            "-e", f"PACKAGES={' '.join(PACKAGES)}",
            "-e", f"VERSION={version}",
            BUILD_IMAGE, "bash", "-c", BUILD_SCRIPT,
        ],
        check=True,
    )
    shutil.rmtree(klipper)
    return output_dir / "klipper.bin"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path, help="New directory for the image and dictionary.")
    args = parser.parse_args(argv)
    if args.output_dir.exists() or args.output_dir.is_symlink():
        parser.error(f"{args.output_dir} already exists")
    if shutil.which("docker") is None:
        parser.error("docker is required")
    pinned = pinned_image()
    image = build(args.output_dir, pinned["version"]).read_bytes()
    digest = hashlib.sha256(image).hexdigest()
    print(f"klipper.bin {digest} ({len(image)} bytes)")
    if (digest, len(image)) != (pinned["sha256"], pinned["size"]):
        print("The image differs from the one the THR manifests in firmware/ name.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
