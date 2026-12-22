from __future__ import annotations

import shutil

from . import vo_services
from .errors import InstallerError
from .models import RuntimePaths
from .naming import CACHE_DIRECTORY, has_marker


# Notifications (vo-services notify) for Valve Oil UI's Settings, through the Fluidd nginx site (see
# remote_screen.NGINX_BLOCK). The service follows Klipper only while a destination is set up, and sends through Apprise
# with system/vo_notify.py, which unpacks Apprise from the installed bundle (~/valve-oil) into CACHE the first time.
UNIT_OPERATION = "notify_service_unit"
UNIT = "vo-notify.service"
UNIT_FILE = f"/etc/systemd/system/{UNIT}"
LISTEN_PORT = 7136
CACHE = f"{CACHE_DIRECTORY}/notify"  # in the printer user's home
# Changed only while the package's vo-services is in place, so the service never runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({UNIT_OPERATION})

UNIT_MARKER = "# vo:notify-unit\n"

# Restarting the unit without the program, before install or after restore, is a clean no-op. The service makes its
# folders in the printer user's home, where a fresh printer has neither yet, and writes nowhere else.
UNIT_CONTENT = UNIT_MARKER + f"""\
# Sends notifications about the printer to the services set up in Valve Oil UI. Installed by Valve Oil.
[Unit]
Description=Valve Oil notifications
After=network.target
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=simple
User=qidi
ExecStart={vo_services.command("notify")}
Restart=on-failure
RestartSec=10
Nice=19
CPUAffinity=0
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/home/qidi
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
"""


def patch_unit(current: str) -> str:
    if current == "" or has_marker(current, UNIT_MARKER):
        return UNIT_CONTENT
    raise InstallerError(f"Existing {UNIT_FILE} is unrecognized and was preserved.")


def remove_cache(paths: RuntimePaths) -> None:
    """Apprise unpacked and the service's working files, at uninstall. The destinations stay, as the filament library
    does, for a later install."""
    shutil.rmtree(paths.printer_data_root.parent / CACHE, ignore_errors=True)
