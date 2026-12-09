#!/usr/bin/env python3
"""Check that each published release's updater can load this checkout's installer/package.yaml and read the installed
state this checkout writes.

An update check or Update now on an earlier release installs the new release, then loads the new bundle's
package.yaml with the parser it is running, the earlier release's. A value that parser rejects ends the update with an
error after it installed. The installed version is then recorded as unknown, and a reboot the install left pending
waits for the next hourly check. This loads package.yaml with installer/runtime/manifest.py from each release tag
from OLDEST on, in a Python that sees only that release's runtime and the yaml it vendors.

That updater then reads the installed state with its own code: where the new package.yaml says it is
(config/vo_state.json), and, for releases from 26.11.22.3 on, where its own package.yaml says (config/vo_state.yaml).
Its install, uninstall, and restore read the YAML copy the same way. So a state this checkout writes, holding text
QIDI's files carry, has to read back the same through each release's auto_update.installed_release and
state_file.load_installed_state, by both names.

Releases before OLDEST already can't load it, as fields later releases need are ones their parsers reject. Release
tags come from git; CI's checkout fetches them all, and `git fetch --tags` does elsewhere.
"""
from __future__ import annotations

import argparse
import io
import json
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
# The first release whose own package.yaml names the state config/vo_state.yaml.
VO_NAMES = "26.11.22.3"
TAG = re.compile(r"v(\d+(?:\.\d+)+)")
# Text compared by code point, so the comparison can't join or split surrogates the way a JSON round trip does.
CANONICAL = """
def canonical(value):
    if isinstance(value, dict):
        return sorted([canonical(key), canonical(item)] for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return [canonical(item) for item in value]
    if isinstance(value, str):
        return ["text", [ord(char) for char in value]]
    return value
"""
LOADER = CANONICAL + """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from installer.runtime.manifest import load_manifest
load_manifest(Path(sys.argv[2]))
from installer.runtime import auto_update
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.state_file import load_installed_state
printer_data = sys.argv[3]
environ = {"VO_PRINTER_DATA_ROOT": printer_data, "TLTG_OPTIMIZED_PRINTER_DATA_ROOT": printer_data}
read = {}
# The new bundle's package.yaml, as the updater reloads it after the install, then the release's own.
for bundle in (Path(sys.argv[2]).parents[1], Path(sys.argv[1])):
    paths = resolve_runtime_paths(bundle_root=bundle, environ=environ)
    record = load_manifest(paths.installer_root / "package.yaml").state_file
    if not (paths.printer_data_root / record).name.startswith("vo_state."):
        continue  # releases before 26.11.22.3 name it tltg_optimized_state.yaml, which an install moves
    installed = getattr(auto_update, "installed_release", None)
    state = load_installed_state(paths.printer_data_root / record)
    read[record] = {
        "installed_release": installed(paths) if installed else state.package_version,
        "patch_ledger": [entry.__dict__ for entry in state.patch_ledger],
        "source_patches": [entry.original_bytes.hex() for entry in state.source_patches],
        "system_ledger": state.system_ledger,
    }
print(json.dumps({record: {field: canonical(value) for field, value in fields.items()}
                  for record, fields in read.items()}))
"""
exec(CANONICAL)


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def release_tags() -> list[str]:
    tags = subprocess.run(["git", "tag", "--list", "v*"], cwd=REPO_ROOT, check=True, capture_output=True,
                          text=True).stdout.split()
    versions = [match.group(1) for match in map(TAG.fullmatch, tags) if match]
    return [f"v{version}" for version in sorted(versions, key=_version_key)
            if _version_key(version) >= _version_key(OLDEST)]


def write_state(printer_data: Path) -> dict:
    """Write an installed state with this checkout's code, holding the kinds of text QIDI's files and the host carry,
    and return what each release must read back from it."""
    sys.path[:0] = [str(REPO_ROOT / "installer/runtime/vendor"), str(REPO_ROOT)]
    import hashlib
    from installer.runtime.manifest import load_manifest
    from installer.runtime.models import (InstalledState, ManagedTreeFileRecord, ManagedTreeState, PatchLedgerEntry,
                                          SourcePatchState)
    from installer.runtime.state_file import write_installed_state

    manifest = load_manifest(MANIFEST)
    qidi_text = "执行 M84：正在重置归零状态标志位..."
    original = f"# {qidi_text} 🙂\n".encode("utf-8")
    ledger = {
        "policy": {"block_qidi_updates": True, "auto_updates": None},
        "restore_preimages": {"qidi_text": {"text": qidi_text, "emoji": "🙂", "controls": "\x00\x1f\x7f\x85\x9f",
                                            "separators": "  ", "noncharacters": "￾￿"}},
        "outcomes": {"k" * 1022: [0, -1, 2 ** 70, True, False, None, [], {}]},
    }
    state = InstalledState(
        schema_version=1, package_id=manifest.package.id, package_version=manifest.package.version,
        runtime_firmware="01.01.07.02", backup_label=f"{manifest.backup.label_prefix}-check",
        installed_at="2026-12-08T00:00:00Z",
        managed_tree=ManagedTreeState(root="config/vo-macros", files=(
            ManagedTreeFileRecord(path="config/vo-macros/globals.cfg", sha256="0" * 64),)),
        patch_ledger=(PatchLedgerEntry(id="qidi_text", file="config/printer.cfg", section="gcode_macro M84",
                                       option="gcode", expected=f"RESPOND MSG=\"{qidi_text}\"", desired="M18",
                                       install_result="applied"),),
        source_patches=(SourcePatchState(id="qidi_source", destination="klippy/extras/qidi_text.py",
                                         firmware="01.01.07.02", original_sha256=hashlib.sha256(original).hexdigest(),
                                         desired_sha256="1" * 64, original_mode=0o644, original_bytes=original,
                                         install_result="applied"),),
        system_ledger=ledger,
    )
    write_installed_state(printer_data / manifest.state_file, state)
    return {
        "installed_release": state.package_version,
        "patch_ledger": [entry.__dict__ for entry in state.patch_ledger],
        "source_patches": [original.hex()],
        "system_ledger": ledger,
    }


def load_with(tag: str, manifest: Path, printer_data: Path, expected: dict, workdir: Path) -> str | None:
    """What tag's updater gets wrong loading manifest and reading the state, or None when nothing."""
    archive = subprocess.run(["git", "archive", tag, "installer/runtime", "installer/package.yaml"], cwd=REPO_ROOT,
                             check=True, capture_output=True).stdout
    root = workdir / tag
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(root, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    result = subprocess.run([sys.executable, "-I", "-c", LOADER, str(root), str(manifest), str(printer_data)],
                            cwd=root, capture_output=True, text=True)
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        return lines[-1] if lines else f"exit status {result.returncode}"
    read = json.loads(result.stdout)
    want = json.loads(json.dumps({field: canonical(value) for field, value in expected.items()}))
    for record, got in read.items():
        differs = sorted(field for field in want if got.get(field) != want[field])
        if differs:
            return f"reads the installed state at {record} differently: {', '.join(differs)}"
    if "config/vo_state.json" not in read:
        return "didn't read the installed state where the new package.yaml names it"
    if _version_key(tag[1:]) >= _version_key(VO_NAMES) and "config/vo_state.yaml" not in read:
        return "didn't read the installed state where its own package.yaml names it"
    return None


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
        printer_data = Path(workdir) / "printer_data"
        (printer_data / "config").mkdir(parents=True)
        expected = write_state(printer_data)
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
            errors = dict(zip(tags, pool.map(
                lambda tag: load_with(tag, manifest, printer_data, expected, Path(workdir)), tags)))
    failed = {tag: error for tag, error in errors.items() if error is not None}
    for tag, error in failed.items():
        print(f"{tag}'s updater: {error}", file=sys.stderr)
    if failed:
        print("Earlier releases load the new package.yaml and read the installed state after an update; write them so "
              "their code accepts them.", file=sys.stderr)
        return 1
    print(f"{manifest.name} loads, and the installed state reads back the same, with the code of each release from "
          f"{tags[0]} to {tags[-1]} ({len(tags)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
