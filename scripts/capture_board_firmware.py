#!/usr/bin/env python3
"""Read a printer's board firmware without changing it, for adding a printer Valve Oil doesn't list yet.

Run on the printer from a checkout of this repository, with the printer idle and every heater off:

    python3 scripts/capture_board_firmware.py

It reads the THR, the mainboard, and each USB QIDI Box the same way the installer does before it installs
(installer/runtime/board_firmware.py `read_session`): Klipper, the touchscreen, and the update timer stop for under a
minute, each board tool's read-only `snapshot` reads the bootloader and application, and the services start again.
Nothing is reset, erased, or programmed. A board whose MCU isn't the one its tool expects is not read.

It writes two files to the home folder:

- board-firmware-<time>.json, the shareable report: hashes, sizes, versions, and the MCU model of each board, with no
  MCU unique IDs and no firmware bytes.
- board-firmware-<time>.tar.gz, the reads themselves (bootloader and application binaries). Send it privately; it is
  not for a public issue or pull request.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from installer.runtime import board_firmware  # noqa: E402
from installer.runtime.box_firmware import BACKUP_DIRECTORY as BOX_BACKUP_DIRECTORY, discover_boxes  # noqa: E402
from installer.runtime.errors import InstallerError  # noqa: E402
from installer.runtime.mainboard_firmware import BACKUP_DIRECTORY as MAINBOARD_BACKUP_DIRECTORY  # noqa: E402
from installer.runtime.models import RuntimePaths  # noqa: E402
from installer.runtime.reporter import PlainReporter  # noqa: E402
from installer.runtime.thr_firmware import BACKUP_DIRECTORY as THR_BACKUP_DIRECTORY  # noqa: E402

REPOSITORY = Path(__file__).resolve().parents[1]
MOONRAKER = "http://127.0.0.1:7125/printer/objects/query?print_stats"
MCU_FIELDS = ("mcu_version", "mcu_build_versions", "mcu_constants")


def runtime_paths(home: Path) -> RuntimePaths:
    printer_data = home / "printer_data"
    unused = printer_data / ".vo_board_capture_unused"
    return RuntimePaths(bundle_root=REPOSITORY, installer_root=REPOSITORY / "installer", printer_data_root=printer_data,
                        config_root=printer_data / "config", firmware_manifest_path=unused, moonraker_url=MOONRAKER,
                        lock_path=unused, recovery_sentinel_path=unused, backup_root=unused)


def klipper_reported(paths: RuntimePaths, objects: list[str]) -> dict:
    """What Klipper reports for each board before the read: its version, build versions, and MCU constants."""
    parts = urllib.parse.urlsplit(paths.moonraker_url)
    query = "&".join(urllib.parse.quote(name, safe="") + "=" + ",".join(MCU_FIELDS) for name in objects)
    try:
        with urllib.request.urlopen(urllib.parse.urlunsplit(parts._replace(query=query)), timeout=5) as response:
            status = json.load(response)["result"]["status"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {name: status.get(name) for name in objects}


def main() -> int:
    home = Path.home()
    paths = runtime_paths(home)
    reporter = PlainReporter()
    boxes = discover_boxes(paths)
    boards = [("thr", "thr", None), ("mcu", "mcu", None)] + [(f"box{box.number}", "box", box) for box in boxes]
    objects = ["mcu THR", "mcu"] + [f"mcu {box.name}" for box in boxes]
    reported = klipper_reported(paths, objects)
    roots = [paths.printer_data_root / name
             for name in (THR_BACKUP_DIRECTORY, MAINBOARD_BACKUP_DIRECTORY, BOX_BACKUP_DIRECTORY)]
    existing = {entry for root in roots if root.is_dir() for entry in root.iterdir()}

    try:
        reads = board_firmware.read_session(
            paths, reporter, boards, environ=dict(os.environ), input_stream=sys.stdin, run=subprocess.run,
            urlopen=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic,
            resolve_usb=board_firmware.usb_path_for_serial)
    except InstallerError as exc:
        reporter.line("No board was read: " + exc.message)
        return 1

    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    summary = {"klipper_reported": reported, "boards": {}}
    for name, (_, report, problem) in reads.items():
        summary["boards"][name] = (board_firmware.shareable_report(report) if report is not None
                                   else {"problem": problem})
    shareable = home / f"board-firmware-{stamp}.json"
    shareable.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    private = home / f"board-firmware-{stamp}.tar.gz"
    sessions = sorted(entry for root in roots if root.is_dir() for entry in root.iterdir() if entry not in existing)
    with tarfile.open(private, "w:gz") as archive:
        for session in sessions:
            archive.add(session, arcname=f"{session.parent.name}/{session.name}")
    os.chmod(private, 0o600)

    read = [name for name, (_, report, _) in reads.items() if report is not None]
    reporter.line(f"Read {len(read)} of {len(reads)} boards: " + (", ".join(read) or "none") + ".")
    for name, (_, report, problem) in reads.items():
        if report is None:
            reporter.line(f"{name}: {problem}")
    reporter.line("No board firmware was changed.")
    reporter.line(f"Shareable report: {shareable}")
    reporter.line(f"Board reads (send privately): {private}")
    return 0 if len(read) == len(reads) else 1


if __name__ == "__main__":
    raise SystemExit(main())
