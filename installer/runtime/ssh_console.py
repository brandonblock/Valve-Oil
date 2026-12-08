from __future__ import annotations

from . import vo_services
from .errors import InstallerError
from .naming import has_marker


# Valve Oil UI's SSH console reaches a package-owned service through the Fluidd nginx site (see
# remote_screen.NGINX_BLOCK), which runs `vo-services ssh-console` (vo_services.py) as the printer's user. systemd
# listens on its port (SOCKET) and starts the service on the first connection; the service exits when nothing is left
# for it to do, so it holds no memory while the console is unused. The socket is the unit install enables and
# restarts: PartOf= carries its stop and restart to the service, so uninstall stops a running console, and an update
# that restarts the socket restarts a running console without starting an idle one.
SERVICE_OPERATION = "ssh_console_unit"
SOCKET_OPERATION = "ssh_console_socket"
SERVICE = "vo-ssh-console.service"
SOCKET = "vo-ssh-console.socket"
SERVICE_FILE = f"/etc/systemd/system/{SERVICE}"
SOCKET_FILE = f"/etc/systemd/system/{SOCKET}"
LISTEN_PORT = 7134
# Changed only while the package's vo-services is in place, so the console never runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({SERVICE_OPERATION, SOCKET_OPERATION})

# Package-created files start with a marker line so later package versions replace earlier ones.
SERVICE_MARKER = "# vo:ssh-console-unit\n"
SOCKET_MARKER = "# vo:ssh-console-socket\n"

# The shells run in the service's control group: KillMode=control-group ends them with it. Nice and the CPUs keep them
# off Klipper's (service_priority.py). The shells are what the printer's user gets over SSH, sudo included, so the
# unit has none of the other services' sandboxing.
SERVICE_CONTENT = SERVICE_MARKER + f"""\
# Runs the shells of Valve Oil UI's SSH console, started by vo-ssh-console.socket. Installed by Valve Oil.
[Unit]
Description=Valve Oil SSH console
Requires={SOCKET}
After={SOCKET} network.target
PartOf={SOCKET}
ConditionPathExists={vo_services.PROGRAM_FILE}

[Service]
Type=notify
User=qidi
ExecStart={vo_services.command("ssh-console")}
RuntimeDirectory=vo-ssh-console
KillMode=control-group
Restart=no
Nice=10
CPUAffinity=0 3
"""

SOCKET_CONTENT = SOCKET_MARKER + f"""\
# Starts the Valve Oil SSH console when Valve Oil UI connects. Installed by Valve Oil.
[Unit]
Description=Valve Oil SSH console socket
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
