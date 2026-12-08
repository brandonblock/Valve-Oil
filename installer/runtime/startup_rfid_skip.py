"""Leaves out QIDI's start-up Box RFID read while an install runs.

After each Klipper start QIDI's start-up G-code reads every Box slot's spool tag and keeps Klipper busy until it ends,
about 30 s for each slot with filament whose tag it can't read. An install restarts Klipper more than once and waits
for it to be ready and idle after each restart. While this marker holds the current boot ID, vo_box_rfid leaves the
read out and says so in the console. The install removes the marker when it ends, and the read runs at the next
Klipper start. A reboot changes the boot ID, so a marker an interrupted install left behind skips nothing.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from .fs_atomic import atomic_delete, atomic_write_text
from .models import RuntimePaths

MARKER = ".vo_skip_box_rfid_read"  # in printer_data; box_rfid.SKIP_INIT_READ


@contextmanager
def skipped_during(paths: RuntimePaths) -> Iterator[None]:
    path = paths.printer_data_root / MARKER
    try:
        boot_id = paths.boot_id_path.read_text(encoding="utf-8").strip()
        if not boot_id:
            raise ValueError("empty boot ID")
        atomic_write_text(path, boot_id + "\n", mode=0o644, force_mode=True)
    except (OSError, ValueError):
        # Without the marker the read runs as it always has, and the install waits for it.
        yield
        return
    try:
        yield
    finally:
        atomic_delete(path)
