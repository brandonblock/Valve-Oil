"""Valve Oil's login message header, in place of QIDI's "QIDI TECH" banner.

QIDI's system image (MKS's Armbian base) builds the SSH and console login message from /etc/update-motd.d, which PAM's
pam_motd runs at each login. Its 10-mks-header draws "QIDI TECH" with toilet and a warranty notice, and exits early
when /etc/default/armbian-motd lists "header" in MOTD_DISABLE; the file isn't there on the Max 4, Plus 5, or Smart 5.
No Debian package owns these files, and QIDI's firmware packages don't write them.

The install adds Valve Oil's header beside QIDI's and switches QIDI's off with that setting, editing none of QIDI's
files; uninstall removes both, which brings QIDI's header back. An armbian-motd file Valve Oil didn't write is kept,
and QIDI's header then shows above Valve Oil's.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from .errors import InstallerError
from .naming import has_marker

HEADER_OPERATION = "login_banner_header"
SETTING_OPERATION = "login_banner_setting"
# Runs after QIDI's 10-mks-header and before its 20-uname.
HEADER_FILE = "/etc/update-motd.d/10-valve-oil-header"
SETTING_FILE = "/etc/default/armbian-motd"
HEADER_PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_login_banner.py"
# run-parts runs only executable files.
HEADER_MODE = "0755"
HEADER_MARKER = "#!/usr/bin/python3 -IS\n# vo:login-banner\n"
SETTING_MARKER = "# vo:login-banner-setting\n"
SETTING_CONTENT = SETTING_MARKER + """\
# Switches off QIDI's login header (/etc/update-motd.d/10-mks-header) for Valve Oil's. Installed by Valve Oil.
MOTD_DISABLE="header"
"""


@lru_cache(maxsize=1)
def header_source() -> str:
    try:
        source = HEADER_PAYLOAD.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError(f"The login header is missing from the package: {exc}") from exc
    if not source.startswith(HEADER_MARKER):
        raise InstallerError("The login header lacks its package marker.")
    compile(source, HEADER_FILE, "exec")
    return source


def _patch_created(current: str, desired: str, marker: str, name: str) -> str:
    if current == "" or has_marker(current, marker):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def patch_header(current: str) -> str:
    return _patch_created(current, header_source(), HEADER_MARKER, HEADER_FILE)


def patch_setting(current: str) -> str:
    return _patch_created(current, SETTING_CONTENT, SETTING_MARKER, SETTING_FILE)
