from __future__ import annotations

from . import vo_services
from .errors import InstallerError
from .naming import has_marker


# Valve Oil's filament library (filament_library.py) is served to Valve Oil UI and Valve Oil's Fluidd through the
# Fluidd nginx site (see remote_screen.NGINX_BLOCK) by `vo-services filaments` (vo_services.py), the library's only
# writer besides the installer. It keeps the copy of the library the VO screen reads current. It reads the ID registry
# from the installed bundle (installer/filaments/ids.json under ~/valve-oil).
UNIT_OPERATION = "filaments_service_unit"
UNIT = "vo-filaments.service"
UNIT_FILE = f"/etc/systemd/system/{UNIT}"
# 7132 is OctoEverywhere's status API (addons.OCTOEVERYWHERE_STATUS_PORT).
LISTEN_PORT = 7135
LIBRARY_DIR = "/home/qidi/printer_data/valve_oil"
# Changed only while the package's vo-services is in place, so the service never runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({UNIT_OPERATION})

UNIT_MARKER = "# vo:filaments-unit\n"

# Restarting the unit without the program, before install or after restore, is a clean no-op. The service writes only
# the library's folder, and reaches Moonraker over the loopback; the "-" lets it start before an install has made the
# folder.
UNIT_CONTENT = UNIT_MARKER + f"""\
# Serves Valve Oil's filament library to Valve Oil UI and Fluidd. Installed by Valve Oil.
[Unit]
Description=Valve Oil filament library
After=network.target
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=simple
User=qidi
ExecStart={vo_services.command("filaments")}
Restart=on-failure
RestartSec=10
Nice=10
CPUAffinity=0
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=-{LIBRARY_DIR}
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
"""


def patch_unit(current: str) -> str:
    if current == "" or has_marker(current, UNIT_MARKER):
        return UNIT_CONTENT
    raise InstallerError(f"Existing {UNIT_FILE} is unrecognized and was preserved.")
