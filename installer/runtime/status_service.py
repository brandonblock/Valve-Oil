from __future__ import annotations

from . import vo_services
from .errors import InstallerError
from .naming import has_marker


# The Valve Oil section of Fluidd and Valve Oil UI reach a package-owned status and settings service through the Fluidd
# nginx site (see remote_screen.NGINX_BLOCK), which runs `vo-services status` (vo_services.py). It reads the
# pending-work status file (valve_oil_status), switches the automatic-update enrollment, and starts "update now" runs,
# which outlive a restart of the service. Releases before it moved into vo-services ran it from SERVER_FILE; install and
# update remove the package's copy, and leave one an operator changed, which nothing runs.
UNIT_OPERATION = "status_service_unit"
SERVER_OPERATION = "status_service_server"
UNIT = "vo-status.service"
UNIT_FILE = f"/etc/systemd/system/{UNIT}"
SERVER_FILE = "/usr/local/lib/vo_status.py"
SERVER_LABEL = "Valve Oil vo_status.py"
LISTEN_PORT = 7133
# Changed only while the package's vo-services is in place, so the service never runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({UNIT_OPERATION, SERVER_OPERATION})

# Package-created files start with a marker line so later package versions replace earlier ones.
SERVER_MARKER = "# vo:status-server\n"
UNIT_MARKER = "# vo:status-unit\n"

# Restarting the unit without the program, before install or after restore, is a clean no-op. Like the add-ons
# service, the runs it starts run as root through systemd-run and write system files, so the unit has no sandboxing;
# KillMode=process lets a running update finish when the service restarts, as the update's own install restarts it.
UNIT_CONTENT = UNIT_MARKER + f"""\
# Reports Valve Oil's pending updates and switches automatic updates for Fluidd and Valve Oil UI. Installed by Valve Oil.
[Unit]
Description=Valve Oil status and settings
After=network.target
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=simple
User=qidi
ExecStart={vo_services.command("status")}
Restart=on-failure
RestartSec=10
KillMode=process
Nice=10
CPUAffinity=0

[Install]
WantedBy=multi-user.target
"""


def _patch_created(current: str, desired: str, marker: str, name: str) -> str:
    if current == "" or has_marker(current, marker):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def patch_server(current: str) -> str:
    """The earlier releases' Python file goes: "" for the package's copy, which is removed, and any other is refused."""
    return _patch_created(current, "", SERVER_MARKER, SERVER_FILE)


def patch_unit(current: str) -> str:
    return _patch_created(current, UNIT_CONTENT, UNIT_MARKER, UNIT_FILE)
