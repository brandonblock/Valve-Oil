#!/usr/bin/env python3
"""Check that each published release's updater can load this checkout's installer/package.yaml.

An update check or Update now on an earlier release installs the new release, then loads the new bundle's
package.yaml with the parser it is running, the earlier release's. A value that parser rejects ends the update with an
error after it installed. The installed version is then recorded as unknown, and a reboot the install left pending
waits for the next hourly check. This loads package.yaml with installer/runtime/manifest.py from each release tag
from OLDEST on, in a Python that sees only that release's runtime and the yaml it vendors.

Releases before OLDEST already can't load it, as fields later releases need are ones their parsers reject. Release
tags come from git; CI's checkout fetches them all, and `git fetch --tags` does elsewhere.
"""
from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = REPO_ROOT / "installer/package.yaml"
OLDEST = "26.11.11.2"
TAG = re.compile(r"v(\d+(?:\.\d+)+)")
LOADER = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from installer.runtime.manifest import load_manifest
load_manifest(Path(sys.argv[2]))
"""


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def release_tags() -> list[str]:
    tags = subprocess.run(["git", "tag", "--list", "v*"], cwd=REPO_ROOT, check=True, capture_output=True,
                          text=True).stdout.split()
    versions = [match.group(1) for match in map(TAG.fullmatch, tags) if match]
    return [f"v{version}" for version in sorted(versions, key=_version_key)
            if _version_key(version) >= _version_key(OLDEST)]


def load_with(tag: str, manifest: Path, workdir: Path) -> str | None:
    """The error tag's parser raises loading manifest, or None when it loads."""
    archive = subprocess.run(["git", "archive", tag, "installer/runtime"], cwd=REPO_ROOT, check=True,
                             capture_output=True).stdout
    root = workdir / tag
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(root, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    result = subprocess.run([sys.executable, "-I", "-c", LOADER, str(root), str(manifest)], cwd=root,
                            capture_output=True, text=True)
    if result.returncode == 0:
        return None
    lines = result.stderr.strip().splitlines()
    return lines[-1] if lines else f"exit status {result.returncode}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest", nargs="?", type=Path, default=MANIFEST)
    args = parser.parse_args()
    manifest = args.manifest.resolve()
    tags = release_tags()
    if not tags:
        print(f"No release tags from v{OLDEST} on; fetch them with `git fetch --tags`", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="vo-release-parsers-") as workdir:
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
            errors = dict(zip(tags, pool.map(lambda tag: load_with(tag, manifest, Path(workdir)), tags)))
    failed = {tag: error for tag, error in errors.items() if error is not None}
    for tag, error in failed.items():
        print(f"{tag}'s updater can't load {manifest.name}: {error}", file=sys.stderr)
    if failed:
        print("Earlier releases load the new package.yaml after an update; write it so their parsers accept it.",
              file=sys.stderr)
        return 1
    print(f"{manifest.name} loads with the parser of each release from {tags[0]} to {tags[-1]} ({len(tags)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
