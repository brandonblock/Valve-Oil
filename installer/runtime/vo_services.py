"""vo-services, the native program Valve Oil's background services run from, one subcommand each.

The package carries the build of rust/ in installer/system/vo_services/ (scripts/build_vo_services.py makes it). The
installer puts it at PROGRAM_FILE as a guarded host patch, owned by root and writable only by root, in a root-owned
directory, so a service running as qidi can't replace what a root service runs. A new build is written beside it and
renamed into place, so a running service keeps the old file until it restarts. The installer recognizes a package
build at that path by the marker compiled into it, and the ledger records each build's SHA-256 to roll back to.

The units of the services that have moved run `PROGRAM_FILE <subcommand>`; each restarts when the program changes.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

from .errors import InstallerError

OPERATION = "vo_services_program"
DIRECTORY = "/usr/local/lib/valve-oil"
PROGRAM_FILE = f"{DIRECTORY}/vo-services"
MODE = "0755"
PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_services/vo-services"
# Compiled into every build (rust/vo-services/src/main.rs MARKER), and printed by `vo-services --version`.
MARKER = b"vo:services-program"
LABEL = "Valve Oil services program"
# The units that run the program, which restart when it changes. The VO screen's starts only while it is installed and
# hasn't fallen back (vo_screen_service.py), so a restart leaves it stopped otherwise. The SSH console and the network
# share restart through their sockets (ssh_console.py, shares_service.py), which restart them only while they run.
UNITS = ("vo-qidi-block.service", "vo-remote-screen.service", "vo-qidi-agent.service", "vo-addons.service",
         "vo-status.service", "vo-filaments.service", "vo-notify.service", "vo-screen.service", "vo-ssh-console.socket",
         "vo-shares.socket")
UNRECOGNIZED = f"Existing {PROGRAM_FILE} is not Valve Oil's program and was preserved."


@lru_cache(maxsize=None)
def bundled() -> bytes:
    """The package's build."""
    try:
        program = PAYLOAD.read_bytes()
    except OSError as exc:
        raise InstallerError(f"The package's {PAYLOAD.name} is missing: {exc}") from exc
    if not program.startswith(b"\x7fELF") or MARKER not in program:
        raise InstallerError(f"The package's {PAYLOAD.name} lacks its package marker.")
    return program


def bundled_sha256() -> str:
    return _sha256(bundled())


@lru_cache(maxsize=2)
def _sha256(program: bytes) -> str:
    return hashlib.sha256(program).hexdigest()


def recognized(content: bytes) -> bool:
    """Whether a file is a build of this package, this release's or another's."""
    return content.startswith(b"\x7fELF") and MARKER in content


def patch(current: bytes) -> bytes:
    """The package's build in place of nothing or an earlier build; anything else is preserved."""
    if current == b"" or recognized(current):
        return bundled()
    raise InstallerError(UNRECOGNIZED)


def command(subcommand: str) -> str:
    """A unit's ExecStart for one service."""
    return f"{PROGRAM_FILE} {subcommand}"
