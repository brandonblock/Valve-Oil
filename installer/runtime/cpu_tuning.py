from __future__ import annotations

import glob
import os
import re
from functools import lru_cache
from pathlib import Path

from .errors import InstallerError
from .naming import has_marker


# QIDI's qidi-tuning.service runs /home/qidi/QIDI_Client/bin/tuning.sh, which pins processes to CPUs with taskset,
# renices nginx and ustreamer, and pins the toolhead serial port's interrupt (ttyS4) to CPU 2 and the USB host
# controllers' (usb2, usb3; the mainboard is on usb2) to CPU 3. The unit is Type=simple with Restart=always around a
# script that exits, so systemd runs it again every 35 s: 8,528 times in 3.5 days on the test Max 4. QIDI's
# irqbalance moves those interrupts again in between, after a Klipper restart within 25 s, putting the USB ones on
# Klipper's CPUs.
#
# The process placement and priorities are now systemd settings in each service's priority drop-in
# (service_priority.py). The qidi-tuning drop-in replaces QIDI's script with one run that pins the same interrupts, and
# the irqbalance drop-in tells irqbalance to leave them alone. A pinned interrupt keeps its CPU when Klipper closes and
# reopens the port.
#
# A mainboard on a UART, as the Smart 5's on ttyS1, is pinned to CPU 1 the same way, beside the toolhead's on CPU 2:
# left to irqbalance, all 7 M of the Smart 5's ttyS1 interrupts were on CPU 0, with the touchscreen and the camera.
# The port is the [mcu] section's serial: in the installed printer.cfg, read at install, so a printer whose mainboard is
# on USB, as the Max 4 and Plus 5, names no UART and pins nothing more.
#
# irqbalance balances every other interrupt over CPUs 0 and 3 only, so the eMMC, Wi-Fi, and Ethernet interrupts stay
# off Klipper's CPUs 1 and 2. irqbalance had put an eMMC or Wi-Fi interrupt (dw-mci) on CPU 2 on the Smart 5 and the
# Plus 5, 2 M and 10 M of them.
#
# /proc/irq/<n> for the port's interrupt appears only once Klipper first opens the port, after qidi-tuning has started
# at boot. So the run waits for each interrupt's directory before pinning it, every interrupt on its own, and the unit
# is Type=simple so that the wait doesn't hold up boot. Pinning once at boot left the port's interrupt on CPU 0 for
# good, since irqbalance leaves it alone. The wait checks every second for WAIT_FAST_TRIES tries, then every
# WAIT_SLOW_SECONDS, so a port Klipper doesn't open, with Klipper stopped by its config, costs next to nothing until it
# does.
TUNING_OPERATION = "qidi_tuning_replacement"
IRQBALANCE_OPERATION = "irqbalance_pinned_irqs"
TUNING_UNIT = "qidi-tuning.service"
IRQBALANCE_UNIT = "irqbalance.service"
TUNING_FILE = f"/etc/systemd/system/{TUNING_UNIT}.d/vo-tuning.conf"
IRQBALANCE_FILE = f"/etc/systemd/system/{IRQBALANCE_UNIT}.d/vo-tuning.conf"
PRINTER_CONFIG = "/home/qidi/printer_data/config/printer.cfg"
TOOLHEAD_UART = "ttyS4"
# The UARTs the mainboard's port is taken from; any other port, such as a USB device, pins nothing.
MAINBOARD_UARTS = tuple(f"ttyS{number}" for number in range(16) if f"ttyS{number}" != TOOLHEAD_UART)
# The CPUs irqbalance leaves alone: Klipper's.
IRQBALANCE_BANNED_CPULIST = "1-2"
WAIT_FAST_TRIES = 60
WAIT_SLOW_SECONDS = 30
# Package-created files start with a marker line so later package versions replace earlier ones.
MARKER = "# vo:cpu-tuning\n"
FILES = {TUNING_OPERATION: TUNING_FILE, IRQBALANCE_OPERATION: IRQBALANCE_FILE}
UNITS = {TUNING_OPERATION: TUNING_UNIT, IRQBALANCE_OPERATION: IRQBALANCE_UNIT}


def _irqs(mainboard_uart: str | None) -> str:
    """Interrupt number and CPU mask pairs, in shell. A port's interrupt is listed in /proc/interrupts only while it's
    open, so it comes from sysfs; QIDI's script matched the USB controllers by name the same way. systemd reads $$ as
    $."""
    mainboard = f'set -- "$$@" "$$(cat /sys/class/tty/{mainboard_uart}/irq 2>/dev/null)" 2; ' if mainboard_uart else ""
    return (
        f'set -- "$$(cat /sys/class/tty/{TOOLHEAD_UART}/irq 2>/dev/null)" 4; '
        + mainboard
        + 'for irq in $$(grep -E "hcd:usb[23]" /proc/interrupts | cut -d: -f1); do set -- "$$@" $$irq 8; done; '
    )


def content(operation: str, mainboard_uart: str | None = None) -> str:
    if mainboard_uart is not None and mainboard_uart not in MAINBOARD_UARTS:
        raise InstallerError(f"{mainboard_uart} is not a serial port Valve Oil pins.")
    irqs = _irqs(mainboard_uart)
    if operation == TUNING_OPERATION:
        wait = (f"n=0; until [ -d /proc/irq/$$1 ]; do n=$$((n+1)); if [ $$n -le {WAIT_FAST_TRIES} ]; then sleep 1; "
                f"else sleep {WAIT_SLOW_SECONDS}; fi; done")
        return MARKER + f"""\
# Replaces QIDI's tuning.sh, which ran again every 35 s, with one run that pins the toolhead serial interrupt to
# CPU 2, a mainboard serial interrupt to CPU 1, and the USB interrupts to CPU 3, each once it exists: a serial
# port's once Klipper opens it. Each service's vo-priority.conf sets its CPUs and priority. Installed by Valve Oil.
[Service]
Type=simple
RemainAfterExit=yes
Restart=no
ExecStart=
ExecStart=/bin/sh -c '{irqs}while [ $$# -ge 2 ]; do [ -n "$$1" ] && ({wait}; echo $$2 > /proc/irq/$$1/smp_affinity) & shift 2; done; wait; exit 0'
"""
    # QIDI's ExecStart, with the pinned interrupts banned from balancing and the rest kept off Klipper's CPUs.
    return MARKER + f"""\
# Keeps irqbalance from moving the serial and USB interrupts that qidi-tuning pins, and from putting any other
# interrupt on Klipper's CPUs. Installed by Valve Oil.
[Service]
Environment=IRQBALANCE_BANNED_CPULIST={IRQBALANCE_BANNED_CPULIST}
ExecStart=
ExecStart=/bin/sh -c '{irqs}bans=; while [ $$# -ge 2 ]; do [ -n "$$1" ] && bans="$$bans --banirq=$$1"; shift 2; done; exec /usr/sbin/irqbalance --foreground --policyscript=/etc/irqbalance.d $$bans'
"""


def patch_dropin(operation: str):
    def patch(current: str, mainboard_uart: str | None = None) -> str:
        if current == "" or has_marker(current, MARKER):
            return content(operation, mainboard_uart)
        raise InstallerError(f"Existing {FILES[operation]} is unrecognized and was preserved.")
    return patch


# Variants for rollback: the drop-in made with any port mainboard_uart can return.
PATCH_VARIANTS = ({"mainboard_uart": None}, *({"mainboard_uart": uart} for uart in MAINBOARD_UARTS))

# Klipper's config syntax, as klippy/configfile.py reads it: a section header or option starts its line, a '#' ends
# the line for finding includes, and [include <glob>] reads the matching files, sorted, relative to the including file.
_LINE = re.compile(r"^(\[[^\n#]*\]|serial[ \t]*[:=][^\n]*)", re.MULTILINE | re.IGNORECASE)
_SERIAL_VALUE = re.compile(r"^serial[ \t]*[:=][ \t]*(\S*)", re.IGNORECASE)
_UART = re.compile(r"^/dev/(ttyS[0-9]+)$")


def mainboard_uart(config: Path) -> str | None:
    """The UART the installed printer's [mcu] section names as its serial port, as Klipper reads printer.cfg and the
    files it includes; None for a mainboard on USB, or a config that can't be read."""
    try:
        stat = config.stat()
    except OSError:
        return None
    # A run asks several times; printer.cfg and its includes are read once while printer.cfg is unchanged.
    return _mainboard_uart(str(config), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=4)
def _mainboard_uart(config: str, mtime_ns: int, size: int) -> str | None:
    serial: str | None = None
    visited: set[Path] = set()

    def read(path: Path) -> None:
        nonlocal serial
        if path in visited:
            return
        visited.add(path)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        in_mcu = False
        for match in _LINE.finditer(text):
            line = match.group(1)
            if line.startswith("["):
                header = line[1:line.rindex("]")].strip()
                if header.startswith("include "):
                    pattern = os.path.join(os.path.dirname(path), header[len("include "):].strip())
                    for name in sorted(glob.glob(pattern)):
                        read(Path(name))
                    in_mcu = False
                else:
                    in_mcu = header == "mcu"
            elif in_mcu:
                value = _SERIAL_VALUE.match(line)
                if value:
                    serial = value.group(1)

    read(Path(config))
    port = _UART.match(serial or "")
    return port.group(1) if port and port.group(1) in MAINBOARD_UARTS else None
