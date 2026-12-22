from __future__ import annotations

from .errors import InstallerError
from .naming import has_marker


# QIDI's makerbase-byid.service runs /root/mcu-id.sh at boot. It waits, with no limit, for a mainboard on USB, writes
# its name to MCU_ID.cfg, removes SAVE_CONFIG's printer-*.cfg backups, and removes all but two of klippy.log's daily
# files. Valve Oil's Box monitor does the first two (vo_box_monitor.py keep_mcu_id), and Klipper keeps 7 daily files
# by itself. QIDI's current packages no longer carry the script, and on the Max 4 the unit fails for want of it.
#
# The Smart 5's mainboard is on a serial port, so there the script never ends: it looks once a second, 0.9% of a CPU
# core, and adds a line to /root/debug_mcu-id.log each time, 4.6 MB in 9 days. The unit is Type=oneshot and
# multi-user.target waits for it, so the printer never finished booting ("systemctl is-system-running" said starting).
OPERATION = "mainboard_id_retired"
UNIT = "makerbase-byid.service"
FILE = f"/etc/systemd/system/{UNIT}.d/vo-retired.conf"
# Package-created files start with a marker line so later package versions replace earlier ones.
MARKER = "# vo:mainboard-id\n"
CONTENT = MARKER + """\
# Replaces QIDI's mcu-id.sh, which waited without end for a mainboard on USB where it's on a serial port. Valve Oil's
# Box monitor keeps MCU_ID.cfg. Installed by Valve Oil.
[Service]
ExecStart=
ExecStart=/bin/true
"""


def patch_dropin(current: str) -> str:
    if current == "" or has_marker(current, MARKER):
        return CONTENT
    raise InstallerError(f"Existing {FILE} is unrecognized and was preserved.")
