"""The printer's memory: whether there is enough for an install, and whether the kernel ran out during one.

The printers have 486 MB. Issue #837's Plus 5 had been up 7 days with about 250 MB held by the kernel as unreclaimable
slab, where printers normally hold 25 to 30 MB, and the out-of-memory killer stopped two updates partway through
System changes. That printer had 175 to 194 MB of available memory and free swap around them, and an update on the same
boot a day earlier went through with 226 MB, using about 120 MB of it. Free zram swap counts for less than it says once
the kernel holds that much, since the compressed pages take memory too. Restarting the printer frees what the kernel
holds.

Issue #848's Q2, whose kernel is built without swap, had 192 MB available five minutes after a restart, with
OctoEverywhere and OctoApp holding about 70 MB, and earlier updates on it had gone through with 46 MB left at their
lowest. So free swap counts at half, as its compressed pages take memory too, and an install needs 120 MB, about what
#837's update used. Around #837's stopped updates that printer had 29 to 42 MB available and 145 to 153 MB of free
swap, 102 to 118 MB counted that way, and 61 and 165 MB, 143 MB, before the one that went through. An install short of
it first stops the add-ons that can wait (addons.MEMORY_STOPPABLE) and counts again.
"""
from __future__ import annotations

import errno
import os
from pathlib import Path
from typing import Callable

from .errors import NotEnoughMemoryError

MEMINFO = Path("/proc/meminfo")
KMSG = Path("/dev/kmsg")
# Below this much available memory and half the free swap an install doesn't start (see the module's docstring).
REQUIRED_KB = 120 * 1024
# The kernel's log holds at most a few hundred kilobytes; past this the read stops.
MAX_KMSG_RECORDS = 20000
# The kernel's timestamps and time.monotonic() run from the same start, but a record is stamped as it is written.
KMSG_SLACK_SECONDS = 5.0


def free_kb() -> int | None:
    """MemAvailable plus half of SwapFree in kB, or None when /proc/meminfo can't be read or lacks MemAvailable."""
    try:
        text = MEMINFO.read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    fields = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        value = rest.split()
        if value and value[0].isdigit():
            fields[name.strip()] = int(value[0])
    if "MemAvailable" not in fields:
        return None
    return fields["MemAvailable"] + fields.get("SwapFree", 0) // 2


def ensure_enough_memory(make_room: Callable[[], bool] = lambda: False) -> int | None:
    """The memory free for the install in kB; raises NotEnoughMemoryError below REQUIRED_KB. Below it, make_room is
    called first, and memory is counted again when it says it freed some. A printer whose memory can't be read goes
    on."""
    free = free_kb()
    if free is not None and free < REQUIRED_KB and make_room():
        free = free_kb()
    if free is not None and free < REQUIRED_KB:
        raise NotEnoughMemoryError(free_mb=free // 1024, required_mb=REQUIRED_KB // 1024)
    return free


def killed_for_memory_since(started: float) -> bool:
    """Whether the kernel's log says its out-of-memory killer stopped a process at or after `started`, a
    time.monotonic() reading. False when the log can't be read."""
    try:
        handle = os.open(KMSG, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return False
    since = (started - KMSG_SLACK_SECONDS) * 1_000_000
    try:
        for _ in range(MAX_KMSG_RECORDS):
            # Each read gives one record, `<priority>,<sequence>,<microseconds since boot>,<flags>;<message>` and its
            # indented properties, and fails with EAGAIN after the newest. One overwritten while it is read fails with
            # EPIPE, and the next read goes on from the oldest still kept.
            try:
                chunk = os.read(handle, 8192)
            except BlockingIOError:
                return False
            except OSError as exc:
                if exc.errno == errno.EPIPE:
                    continue
                return False
            if not chunk:
                return False
            for record in chunk.decode("utf-8", "replace").split("\n"):
                prefix, _, message = record.partition(";")
                fields = prefix.split(",")
                if (len(fields) >= 3 and fields[2].isdigit() and int(fields[2]) >= since
                        and "out of memory: killed process" in message.lower()):
                    return True
        return False
    finally:
        os.close(handle)
