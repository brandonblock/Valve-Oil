from __future__ import annotations

from .errors import InstallerError
from .naming import has_marker


# The printer's Ethernet port has no address of its own: the kernel makes one up at each boot. QIDI's
# makerbase-mac.service runs /root/.set_mac.sh, which waits for eth0 to get an IP address, then takes the port down,
# gives it the address made from the first five bytes of the MD5 of /root/uuid, and brings it up to get an IP address
# again. After that it never ends: every 2 s it starts about ten processes to read eth0's addresses and prints them to
# the journal, which rsyslog copies to two files. That was 5.0% of a CPU core on the Max 4 and 4.3% on the Smart 5
# (2026-12-21), and 31% and 60% of the lines in syslog. Without a network cable it looks for one as often, 3.6% of a core
# on the Plus 5.
#
# The drop-in replaces the script with one run before dhcpcd, which gives eth0 the same address, so the router sees one
# address for the printer and gives it one IP address. The driver is built into QIDI's kernel, so eth0 is there before
# systemd starts, or never. An address stays through the link going down and up, so nothing has to watch it.
#
# As QIDI's script does, a printer without /root/uuid gets one. /root/.mac_addr holds the address too: QIDI's script
# makes a new /root/uuid, and so a new address, when the two disagree, and it runs again after an uninstall.
OPERATION = "ethernet_mac_replacement"
UNIT = "makerbase-mac.service"
FILE = f"/etc/systemd/system/{UNIT}.d/vo-set-once.conf"
# Package-created files start with a marker line so later package versions replace earlier ones.
MARKER = "# vo:ethernet-mac\n"
# The router knows the printer by this address, so the drop-in goes in only where it gives the one QIDI's script gave,
# whatever version of the script the printer has. The script leaves that address in /root/.mac_addr.
CHECK = ("/bin/sh", "-c", '[ -s /root/uuid ] && '
                          '[ "02$(md5sum < /root/uuid | cut -c1-10 | sed "s/../:&/g")" = "$(cat /root/.mac_addr)" ] || '
                          '{ echo "this printer sets its Ethernet address another way"; exit 1; }')
# systemd reads $$ as a literal $. An MD5 of an empty file would give every printer the same address, so the run ends
# without a uuid. eth0 refuses a new address only while it's up.
CONTENT = MARKER + """\
# Gives eth0 its fixed address once, before the network starts. QIDI's script did it after the first DHCP lease and
# then read the address every 2 s for as long as the printer was on. Installed by Valve Oil.
[Unit]
Before=dhcpcd.service

[Service]
Type=oneshot
RemainAfterExit=yes
Restart=no
TimeoutStartSec=10
ExecStart=
ExecStart=/bin/sh -c 'uuid=/root/uuid; saved=/root/.mac_addr; eth0=/sys/class/net/eth0/address; [ -s $$uuid ] || cat /proc/sys/kernel/random/uuid > $$uuid; [ -s $$uuid ] || exit 1; mac=02$$(md5sum < $$uuid | cut -c1-10 | sed "s/../:&/g"); [ $${#mac} -eq 17 ] || exit 1; grep -qx $$mac $$saved 2>/dev/null || echo $$mac > $$saved; [ -e $$eth0 ] || exit 0; [ "$$(cat $$eth0)" = $$mac ] && exit 0; ip link set dev eth0 address $$mac 2>/dev/null && exit 0; ip link set dev eth0 down; ip link set dev eth0 address $$mac; set=$$?; ip link set dev eth0 up; exit $$set'
"""


def patch_dropin(current: str) -> str:
    if current == "" or has_marker(current, MARKER):
        return CONTENT
    raise InstallerError(f"Existing {FILE} is unrecognized and was preserved.")
