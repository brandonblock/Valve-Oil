"""Valve Oil's stand-in for QIDI's touchscreen app's duties besides drawing the screen: the agent service and the USB
drive mounter, their units and udev rules.

The app doesn't run while Valve Oil is installed. vo-qidi-agent.service does its duties instead, running `vo-services
qidi-agent` (vo_services.py): the Moonraker agent QIDI's components call, the print state power-loss resume reads,
resuming after the Klipper errors the app resumed from, box_count, the error list, the file and filament lists, .3mf
files' plate thumbnails under gcodes/.thumbs, and LAN discovery, and also the camera's full capture for timelapse
frames (camera.py). The app's QIDI cloud work, P2P remote access, and AI pause are done by nothing. Releases before the
agent moved into vo-services ran it from /usr/local/lib/vo_qidi_agent.py with its helpers beside it (AGENT_PYTHON),
which install and update remove.
installer/system/vo_usb_mount.py mounts USB drives, started by Valve Oil's udev rule, and a rules file of the same name
as QIDI's makerbase-automount rule switches that mounter off. The Box monitor (box_config.py) keeps MCU_ID.cfg.
vo-qidi-block.service runs `vo-services qidi-block` (vo_services.py) as root, which keeps the printer from reaching QIDI
and the third-party services QIDI's software uses, whichever app is on disk. Releases before it moved into vo-services
ran it from /usr/local/lib/vo_qidi_block.py, which install and update remove.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import vo_services
from .errors import InstallerError

SYSTEM = Path(__file__).resolve().parents[1] / "system"
LIB = "/usr/local/lib"

UNIT = "vo-qidi-agent.service"
UNIT_FILE = f"/etc/systemd/system/{UNIT}"
UNIT_OPERATION = "qidi_agent_unit"
UNIT_MARKER = "# vo:qidi-agent-unit\n"

USB_UNIT_FILE = "/etc/systemd/system/vo-usb-mount@.service"
USB_UNIT_OPERATION = "usb_mount_unit"
USB_UNIT_MARKER = "# vo:usb-mount-unit\n"
USB_RULE_FILE = "/etc/udev/rules.d/99-vo-usb-mount.rules"
USB_RULE_OPERATION = "usb_mount_rule"
USB_RULE_MARKER = "# vo:usb-mount-rule\n"
# A file in /etc/udev/rules.d replaces the one of the same name in /lib/udev/rules.d.
MAKERBASE_RULE_FILE = "/etc/udev/rules.d/60-usbmount.rules"
MAKERBASE_RULE_OPERATION = "usb_mount_makerbase_off"
MAKERBASE_RULE_MARKER = "# vo:usb-mount-makerbase-off\n"

BLOCK_UNIT = "vo-qidi-block.service"
BLOCK_UNIT_FILE = f"/etc/systemd/system/{BLOCK_UNIT}"
BLOCK_UNIT_OPERATION = "qidi_block_unit"
BLOCK_UNIT_MARKER = "# vo:qidi-block-unit\n"


@dataclass(frozen=True)
class Payload:
    operation: str
    name: str  # the file's name in installer/system (USB_MOUNT) or /usr/local/lib, without .py
    marker: str

    @property
    def file(self) -> str:
        return f"{LIB}/{self.name}.py"

    @property
    def source(self) -> Path:
        return SYSTEM / f"{self.name}.py"


USB_MOUNT = Payload("usb_mount", "vo_usb_mount", "# vo:usb-mount\n")
PAYLOADS = (USB_MOUNT,)
PAYLOAD_BY_OPERATION = {payload.operation: payload for payload in PAYLOADS}
# The Python files the agent and the block ran from before they moved into vo-services. Install and update remove the
# package's copies once the units run the program; a copy an operator changed is left in place, and nothing runs it.
AGENT_HELPERS = (
    Payload("qidi_agent_errors", "vo_qidi_errors", "# vo:qidi-errors\n"),
    Payload("qidi_agent_files", "vo_qidi_files", "# vo:qidi-files\n"),
    Payload("qidi_agent_lan", "vo_qidi_lan", "# vo:qidi-lan\n"),
    Payload("camera_keeper", "vo_camera_keeper", "# vo:camera-keeper\n"),
)
AGENT_PYTHON = Payload("qidi_agent", "vo_qidi_agent", "# vo:qidi-agent\n")
BLOCK_PYTHON = Payload("qidi_block", "vo_qidi_block", "# vo:qidi-block\n")
REMOVED = {payload.operation: payload for payload in (*AGENT_HELPERS, AGENT_PYTHON, BLOCK_PYTHON)}
AGENT_PYTHON_OPERATIONS = tuple(payload.operation for payload in (*AGENT_HELPERS, AGENT_PYTHON))

# The service is a Moonraker client like the app it stands in for, so it runs as qidi, off Klipper's CPUs, and below the
# print-critical services. Neither unit sets MemoryMax=, because the printers' kernels have no memory cgroup controller
# to enforce it. The program holds its own memory down, and scripts/measure_vo_services.sh measures the budget.
# The agent writes .3mf files' plate thumbnails under gcodes/.thumbs, which QIDI's app, running as root, made root's.
# Before each start, root gives that tree to qidi, without following links; a missing folder is no failure, and the
# agent makes it. QIDI's app can still write in it, and uninstall leaves it qidi's, as Moonraker needs it for G-code
# thumbnails too.
THUMBNAILS = "/home/qidi/printer_data/gcodes/.thumbs"
UNIT_CONTENT = UNIT_MARKER + f"""\
# Does what QIDI's touchscreen app did besides drawing the screen. Installed by Valve Oil.
[Unit]
Description=Valve Oil stand-in for QIDI's touchscreen app duties
After=moonraker.service network.target
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=simple
User=qidi
ExecStartPre=-+/bin/chown -R -h qidi: {THUMBNAILS}
ExecStart={vo_services.command("qidi-agent")}
Restart=always
RestartSec=5
Nice=10
CPUAffinity=0

[Install]
WantedBy=multi-user.target
"""

USB_UNIT_CONTENT = USB_UNIT_MARKER + f"""\
# Mounts or unmounts a USB drive at printer_data/gcodes/USB; started by Valve Oil's udev rule. Installed by Valve Oil.
[Unit]
Description=Valve Oil USB drive %i
ConditionPathExists={USB_MOUNT.file}

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -S {USB_MOUNT.file} %i
"""

_START = 'RUN+="/bin/systemctl --no-block start vo-usb-mount@{action}-%k.service"'
USB_RULE_CONTENT = USB_RULE_MARKER + f"""\
# Mounts a USB drive's partition when it is added and unmounts it when it is removed. Installed by Valve Oil.
ACTION=="add", SUBSYSTEM=="block", ENV{{ID_BUS}}=="usb", ENV{{DEVTYPE}}=="partition", {_START.format(action="add")}
ACTION=="remove", SUBSYSTEM=="block", ENV{{ID_BUS}}=="usb", {_START.format(action="remove")}
"""

# Root, for /etc/hosts and routes. It is ready once its first check is done, before QIDI's app and Moonraker start, and
# stops after them; stopping removes what it blocked.
BLOCK_UNIT_CONTENT = BLOCK_UNIT_MARKER + f"""\
# Keeps the printer from reaching QIDI and the services QIDI's software uses. Installed by Valve Oil.
[Unit]
Description=Valve Oil block of QIDI's servers
After=local-fs.target
Before=moonraker.service qidi-client.service
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=notify
NotifyAccess=main
TimeoutStartSec=30
ExecStart={vo_services.command("qidi-block")}
Restart=always
RestartSec=5
Nice=10
CPUAffinity=0

[Install]
WantedBy=multi-user.target
"""

MAKERBASE_RULE_CONTENT = MAKERBASE_RULE_MARKER + """\
# Replaces QIDI's makerbase-automount rule, which mounted every USB drive again on each add event, while Valve Oil
# mounts USB drives (99-vo-usb-mount.rules). Installed by Valve Oil; uninstall removes it and QIDI's rule applies again.
"""


@lru_cache(maxsize=None)
def _bundled(name: str) -> str:
    payload = next(payload for payload in PAYLOADS if payload.name == name)
    try:
        source = payload.source.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError(f"{payload.source.name} is missing from the package: {exc}") from exc
    if not source.startswith(payload.marker):
        raise InstallerError(f"{payload.source.name} lacks its package marker.")
    compile(source, payload.file, "exec")
    return source


def _patch_created(current: str, desired: str, marker: str, name: str) -> str:
    if current == "" or current.startswith(marker):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def patcher(operation: str):
    """patch(current) for one of this module's files. For a removed file it returns "" for the package's copy, which
    is removed, and refuses any other."""
    payload = PAYLOAD_BY_OPERATION.get(operation)
    if payload is not None:
        return lambda current: _patch_created(current, _bundled(payload.name), payload.marker, payload.file)
    removed = REMOVED.get(operation)
    if removed is not None:
        return lambda current: _patch_created(current, "", removed.marker, removed.file)
    content, marker, file = {
        UNIT_OPERATION: (UNIT_CONTENT, UNIT_MARKER, UNIT_FILE),
        USB_UNIT_OPERATION: (USB_UNIT_CONTENT, USB_UNIT_MARKER, USB_UNIT_FILE),
        USB_RULE_OPERATION: (USB_RULE_CONTENT, USB_RULE_MARKER, USB_RULE_FILE),
        MAKERBASE_RULE_OPERATION: (MAKERBASE_RULE_CONTENT, MAKERBASE_RULE_MARKER, MAKERBASE_RULE_FILE),
        BLOCK_UNIT_OPERATION: (BLOCK_UNIT_CONTENT, BLOCK_UNIT_MARKER, BLOCK_UNIT_FILE),
    }[operation]
    return lambda current: _patch_created(current, content, marker, file)


# Install order: the mounter before its unit and rule, and makerbase's rule switched off last, once Valve Oil's mounter
# is in place. A moved service's old Python files go before its unit runs the program, so a rollback puts the old unit
# back before the files it runs; the agent's helpers go before the file that imports them, as they came in.
OPERATIONS = (*AGENT_PYTHON_OPERATIONS, UNIT_OPERATION,
              USB_MOUNT.operation, USB_UNIT_OPERATION, USB_RULE_OPERATION, MAKERBASE_RULE_OPERATION,
              BLOCK_PYTHON.operation, BLOCK_UNIT_OPERATION)
# Changed only while the package's vo-services is in place, so neither service runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({*AGENT_PYTHON_OPERATIONS, UNIT_OPERATION, BLOCK_PYTHON.operation, BLOCK_UNIT_OPERATION})


LABELS = {
    **{payload.operation: f"Valve Oil {payload.name}.py" for payload in (*PAYLOADS, *REMOVED.values())},
    UNIT_OPERATION: "Valve Oil touchscreen-app duties unit",
    USB_UNIT_OPERATION: "Valve Oil USB drive mount unit",
    USB_RULE_OPERATION: "Valve Oil USB drive udev rule",
    MAKERBASE_RULE_OPERATION: "QIDI makerbase-automount udev rule switched off",
    BLOCK_UNIT_OPERATION: "Valve Oil QIDI block unit",
}


def restart_service(operation: str) -> str | None:
    """Each service restarts for its own files; the mounter runs per udev event, and udev reads rules itself."""
    if operation in (BLOCK_PYTHON.operation, BLOCK_UNIT_OPERATION):
        return BLOCK_UNIT
    return UNIT if operation in (UNIT_OPERATION, *AGENT_PYTHON_OPERATIONS) else None


def service_unit(operation: str) -> str | None:
    """The unit an operation's file is: install enables it, uninstall stops and disables it."""
    return {UNIT_OPERATION: UNIT, BLOCK_UNIT_OPERATION: BLOCK_UNIT}.get(operation)


def file_for(operation: str) -> str:
    payload = PAYLOAD_BY_OPERATION.get(operation) or REMOVED.get(operation)
    if payload is not None:
        return payload.file
    return {UNIT_OPERATION: UNIT_FILE, USB_UNIT_OPERATION: USB_UNIT_FILE, USB_RULE_OPERATION: USB_RULE_FILE,
            MAKERBASE_RULE_OPERATION: MAKERBASE_RULE_FILE, BLOCK_UNIT_OPERATION: BLOCK_UNIT_FILE}[operation]

