from __future__ import annotations

import re

from .errors import InstallerError
from .touchscreen import QIDI_APP, VO_SCREEN


# Every release's records of this file are under this name, from when the list got QIDI's app.
OPERATION = "moonraker_allowed_qidi_client"
FILE = "/home/qidi/printer_data/moonraker.asvc"
SERVICE = VO_SCREEN.removesuffix(".service")
# What releases before 26.12.23.1 added. QIDI's app doesn't run while Valve Oil is installed, so its controls did nothing.
EARLIER = (QIDI_APP.removesuffix(".service"), QIDI_APP)
# Moonraker reads one unit name per line, with or without its ".service" suffix.
_SERVICE_NAME = re.compile(r"[A-Za-z0-9_.@-]+")


def patch_allowed_services(text: str) -> str:
    # The service controls in Fluidd and Valve Oil UI list only services Moonraker allows.
    names = [line.strip() for line in text.split("\n") if line.strip()]
    if not all(_SERVICE_NAME.fullmatch(name) for name in names):
        raise InstallerError("Moonraker allowed services list is not recognized; preserving it.")
    if any(name in EARLIER for name in names):
        text = "".join(line for line in text.splitlines(keepends=True) if line.strip() not in EARLIER)
    if SERVICE in names or VO_SCREEN in names:
        return text
    # QIDI ships the list without a final newline; the added line uses the file's own line endings.
    newline = "\r\n" if "\r\n" in text else "\n"
    separator = newline if text and not text.endswith("\n") else ""
    return text + separator + SERVICE + newline
