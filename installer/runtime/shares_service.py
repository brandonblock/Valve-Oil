from __future__ import annotations

import shutil

from . import vo_services
from .errors import InstallerError
from .models import RuntimePaths
from .naming import CACHE_DIRECTORY, has_marker


# The network share for Files (vo-services shares), in Valve Oil UI through the Fluidd nginx site (see
# remote_screen.NGINX_BLOCK) and on the VO screen. systemd listens on its port (SOCKET) and starts the service on the
# first request, and the service exits when nobody has used the share for a minute. As with the SSH console
# (ssh_console.py), the socket is the unit install enables and restarts, and PartOf= carries its stop and restart to the
# service, so an update or an uninstall ends a copy.
SERVICE_OPERATION = "shares_service_unit"
SOCKET_OPERATION = "shares_service_socket"
SERVICE = "vo-shares.service"
SOCKET = "vo-shares.socket"
SERVICE_FILE = f"/etc/systemd/system/{SERVICE}"
SOCKET_FILE = f"/etc/systemd/system/{SOCKET}"
LISTEN_PORT = 7139
CACHE = f"{CACHE_DIRECTORY}/shares"  # in the printer user's home
# Changed only while the package's vo-services is in place, so the service never runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({SERVICE_OPERATION, SOCKET_OPERATION})

SERVICE_MARKER = "# vo:shares-unit\n"
SOCKET_MARKER = "# vo:shares-socket\n"

# Each use of the share is a process in the service's control group, so KillMode=control-group ends it with the service,
# and TimeoutStopSec= keeps a server that doesn't answer from holding up a stop or a shutdown. Many NFS servers take a
# client only from a port under 1024, which is the one thing here that needs a capability. A copy is renamed from CACHE
# to gcodes, which two ReadWritePaths= would make two file systems, so it is the whole home.
SERVICE_CONTENT = SERVICE_MARKER + f"""\
# Lists the network share and copies print files from it, started by {SOCKET}. Installed by Valve Oil.
[Unit]
Description=Valve Oil network share
Requires={SOCKET}
After={SOCKET} network.target
PartOf={SOCKET}
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=notify
User=qidi
ExecStart={vo_services.command("shares")}
KillMode=control-group
TimeoutStopSec=5
Restart=no
Nice=10
CPUAffinity=0
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/home/qidi
PrivateTmp=yes
"""

SOCKET_CONTENT = SOCKET_MARKER + f"""\
# Starts the Valve Oil network share service when Files or its settings ask for it. Installed by Valve Oil.
[Unit]
Description=Valve Oil network share socket
ConditionPathExists={vo_services.PROGRAM_FILE}

[Socket]
ListenStream=127.0.0.1:{LISTEN_PORT}
Accept=no

[Install]
WantedBy=sockets.target
"""


def _patch_created(current: str, desired: str, marker: str, name: str) -> str:
    if current == "" or has_marker(current, marker):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def patch_service(current: str) -> str:
    return _patch_created(current, SERVICE_CONTENT, SERVICE_MARKER, SERVICE_FILE)


def patch_socket(current: str) -> str:
    return _patch_created(current, SOCKET_CONTENT, SOCKET_MARKER, SOCKET_FILE)


def remove_cache(paths: RuntimePaths) -> None:
    """The folder copies pass through, at uninstall. The share's settings stay for a later install, as the
    notifications do, and so do the copies among the printer's files."""
    shutil.rmtree(paths.printer_data_root.parent / CACHE, ignore_errors=True)
