from __future__ import annotations

import re
from pathlib import Path

from .errors import InstallerError
from .naming import has_marker


# OpenSSH 8.4 (Debian bullseye, on the Max 4, Plus 5, and Smart 5) lets up to 100 connections sit unauthenticated at
# once (MaxStartups 10:30:100), each for up to 120 s (LoginGraceTime). Each one is a root monitor process and an
# unprivileged child. In issue #594 a burst of connections to a Max 4 started 46 sshd processes within seconds: the
# 18 root monitors held 4-17 MB each (160 MB together), the 21 children about 1.7 MB each, swap filled, and Klipper
# froze for 3.4 s mid-print.
#
# MaxStartups 1:50:3 accepts a connection while none is unauthenticated, drops half of new ones while 1 is, three
# quarters while 2 are, and all of them while 3 are. The handshakes in flight then hold at most about 3 x 11 MB, 33 MB,
# at the incident's sizes, rather than more memory than the printer has. A key login is unauthenticated for under a
# second, so one ssh or scp command after another, and an editor's remote session, get in; logged-in sessions don't
# count against the limit.
# LoginGraceTime 20 frees a connection that never logs in after 20 s instead of 120 s.
#
# sshd takes the first value it reads for each setting, and Debian's /etc/ssh/sshd_config includes
# /etc/ssh/sshd_config.d/*.conf before its own settings, so this file wins over defaults there. A printer whose
# sshd_config doesn't include the directory doesn't get the file. sshd -t checks the config with the file in place, and
# a reload (SIGHUP to the listener) applies it, leaving every open session running.
OPERATION = "sshd_limits"
FILE = "/etc/ssh/sshd_config.d/vo-limits.conf"
SERVICE = "ssh.service"
SSHD_CONFIG = "/etc/ssh/sshd_config"
CHECK = ("/usr/sbin/sshd", "-t")
# Package-created files start with a marker line so later package versions replace earlier ones.
MARKER = "# vo:sshd-limits\n"
CONTENT = MARKER + """\
# Limits SSH connections that haven't logged in yet, so a burst of them can't use up the printer's memory. Installed
# by Valve Oil.
MaxStartups 1:50:3
LoginGraceTime 20
"""
# Rollback and uninstall accept the file made while sshd_config included it, the only time it is made.
PATCH_VARIANTS = ({"included": True},)

_DIRECTORY = FILE.rsplit("/", 1)[0]
# The Include patterns that read this file: Debian's, or the same relative to /etc/ssh.
_INCLUDES = {f"{_DIRECTORY}/*.conf", "sshd_config.d/*.conf"}
_KEYWORD = re.compile(r"^\s*(\S+)\s*(.*)$")


def includes_dropins(config: Path) -> bool:
    """Whether sshd_config reads /etc/ssh/sshd_config.d/*.conf for every connection: an Include of it before any
    Match block, whose settings apply only to the connections it matches."""
    try:
        text = config.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    for line in text.splitlines():
        match = _KEYWORD.match(line)
        if match is None or match.group(1).startswith("#"):
            continue
        keyword = match.group(1).lower()
        if keyword == "match":
            return False
        if keyword == "include" and _INCLUDES & set(match.group(2).split("#", 1)[0].split()):
            return True
    return False


def patch_dropin(current: str, *, included: bool = True) -> str:
    if not included:
        raise InstallerError(f"{SSHD_CONFIG} doesn't include {_DIRECTORY}, so the SSH connection limits weren't added.")
    if current == "" or has_marker(current, MARKER):
        return CONTENT
    raise InstallerError(f"Existing {FILE} is unrecognized and was preserved.")
