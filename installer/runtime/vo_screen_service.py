"""The VO screen's host files: its unit, its fallback unit, the start check both touchscreen apps run, the drop-in that
gives QIDI's app that check, and the backlight rule.

All five are guarded host patches (system_optimizations.py), which every install makes and uninstall removes.
touchscreen.py says how the VO screen, its fallback screen, and QIDI's app share the screen.

The VO screen is `vo-services screen`, a subcommand of the program Valve Oil's services run from (vo_services.py), so
it runs from the root-owned copy of the program the installer keeps at vo_services.PROGRAM_FILE, and restarts with the
other services when that changes (vo_services.UNITS). Its unit starts only while the program is in place. An install
that brings the VO screen gives it the touchscreen through the restart its unit asks for (touchscreen.restart).

The start check draws the fallback screen too, with the install screens' glyphs (font_data) in its FONT line.
"""
from __future__ import annotations

import base64
import json
import struct
import zlib
from functools import lru_cache
from pathlib import Path

from . import touch_canvas, update_screen, vo_services
from .errors import InstallerError
from .naming import has_marker
from .touchscreen import FALLBACK_FILE, QIDI_APP, VO_SCREEN, check_program

CHECK_OPERATION = "vo_screen_check"
FALLBACK_UNIT_OPERATION = "vo_screen_fallback_unit"
UNIT_OPERATION = "vo_screen_unit"
QIDI_DROPIN_OPERATION = "vo_screen_qidi_dropin"
BACKLIGHT_RULE_OPERATION = "vo_screen_backlight_rule"
# Changed only while the package's vo-services is in place, so the VO screen never runs from a program that isn't there.
NEEDS_PROGRAM = frozenset({UNIT_OPERATION})

UNIT_FILE = f"/etc/systemd/system/{VO_SCREEN}"
FALLBACK_UNIT = "vo-screen-fallback.service"
FALLBACK_UNIT_FILE = f"/etc/systemd/system/{FALLBACK_UNIT}"
CHECK_FILE = "/usr/local/lib/vo_screen_check.py"
CHECK_PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_screen_check.py"
QIDI_DROPIN_FILE = f"/etc/systemd/system/{QIDI_APP}.d/vo-screen.conf"
BACKLIGHT_RULE_FILE = "/etc/udev/rules.d/99-vo-screen-backlight.rules"
# The upright screens the VO screen draws on (rust/crates/vo-screen/src/panel/fb.rs), 480x272 scaled down to 9/16.
SIZES = ((800, 480), (480, 272))
# The check's data line, which the installed copy carries the fallback screen's glyphs in.
FONT_LINE = "FONT = None\n"

CHECK_MARKER = "# vo:screen-check\n"
UNIT_MARKER = "# vo:screen-unit\n"
FALLBACK_UNIT_MARKER = "# vo:screen-fallback-unit\n"
QIDI_DROPIN_MARKER = "# vo:screen-qidi-dropin\n"
BACKLIGHT_RULE_MARKER = "# vo:screen-backlight-rule\n"

_CHECK = f"/usr/bin/python3 -I {CHECK_FILE}"
# As root before each start, what the backlight rule does at boot, so the VO screen can dim the panel the first time
# it runs, without waiting for a reboot.
_BACKLIGHT = ("/bin/sh -c 'for f in /sys/class/backlight/*/brightness; do [ -e \"$f\" ] && chgrp video \"$f\" "
              "&& chmod g+w \"$f\"; done; exit 0'")

# Started at boot like QIDI's app, and by the touchscreen helper. It starts only while it hasn't fallen back. It runs
# as qidi with the framebuffer's and touchscreen's groups, off Klipper's CPUs (1 and 2) and behind every other service.
#
# CPUWeight= is what puts it behind them. Nice= ranks only the processes of one service here: once any service has a
# CPUQuota=, systemd shares a CPU between services by weight, 100 for each unless set. With a weight of 10 the VO screen
# gets the CPU nobody else wants, which following a finger takes, and a tenth of what Moonraker gets when both want it,
# still enough to show an emergency stop. The quota of one CPU always leaves Moonraker the other of its two.
#
# Its budget is far lower, 1% of a core idle and 2% printing. The program holds its own memory to its budget (10 MB),
# which is measured (rust/crates/vo-screen/bench/measure.sh). The printers' kernels have no memory cgroup controller,
# so a MemoryMax= would do nothing. A crash restarts it a few times. Once the start limit is hit, or at once for a panel
# it can't draw on (exit status 78), systemd marks it failed and the fallback unit draws the fallback screen.
UNIT_CONTENT = UNIT_MARKER + f"""\
# Valve Oil's touchscreen app, the VO screen. Installed by Valve Oil.
[Unit]
Description=Valve Oil touchscreen app (VO screen)
After=network.target
ConditionPathExists={vo_services.PROGRAM_FILE}
StartLimitIntervalSec=120
StartLimitBurst=4
OnFailure={FALLBACK_UNIT}

[Service]
Type=simple
User=qidi
SupplementaryGroups=video input
ExecCondition={_CHECK} vo-screen
ExecStartPre=+{_BACKLIGHT}
ExecStart={vo_services.command("screen")}
Restart=on-failure
RestartSec=3
RestartPreventExitStatus=78
Nice=10
CPUAffinity=0 3
CPUWeight=10
CPUQuota=100%
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
"""

# Active while its screen is on the touchscreen, so the installer stops and starts it like an app (touchscreen.py).
FALLBACK_UNIT_CONTENT = FALLBACK_UNIT_MARKER + f"""\
# Shows a screen saying the VO screen stopped when it keeps failing, recording why in {FALLBACK_FILE}.
# Installed by Valve Oil.
[Unit]
Description=Valve Oil touchscreen fallback screen
ConditionPathExists={CHECK_FILE}

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart={_CHECK} fallback
"""

# Without the check program, as partway through an uninstall, QIDI's app starts. QIDI's unit restarts the app
# always, and systemd 247 restarts even a start the check skipped, every RestartSec, so the drop-in restarts on
# failure and forces a restart on every exit "always" restarts on. A skipped start stays stopped.
QIDI_DROPIN_CONTENT = QIDI_DROPIN_MARKER + f"""\
# QIDI's touchscreen app starts only while the VO screen isn't installed. Installed by Valve Oil.
[Service]
ExecCondition=/bin/sh -c 'test ! -e {CHECK_FILE} || exec {_CHECK} qidi-client'
Restart=on-failure
RestartForceExitStatus=0 SIGHUP SIGINT SIGTERM SIGPIPE
"""

# The kernel makes the backlight's brightness writable by root only; the VO screen dims and wakes the panel.
BACKLIGHT_RULE_CONTENT = BACKLIGHT_RULE_MARKER + """\
# Lets the video group set the touchscreen's backlight, for the VO screen. Installed by Valve Oil.
SUBSYSTEM=="backlight", ACTION=="add|change", RUN+="/bin/chgrp video /sys%p/brightness", RUN+="/bin/chmod g+w /sys%p/brightness"
"""


def unsupported_reason(device: str = update_screen.FRAMEBUFFER) -> str | None:
    """Why the VO screen can't draw on the framebuffer at `device`, upright or turned; None when it can, or when the
    framebuffer can't be read."""
    try:
        screen = update_screen.read_geometry(device)
    except (OSError, ValueError):
        return None
    if screen.upright in SIZES:
        return None
    return (f"the VO screen draws only on 800x480 and 480x272 touchscreens, and this one is "
            f"{screen.width}x{screen.height}")


@lru_cache(maxsize=1)
def font_data() -> bytes:
    """The styles of the install screens' glyphs the fallback screen draws with, in their file's format
    (touch_canvas.decode_assets) without the sprites."""
    try:
        data = touch_canvas.ASSET_FILE.read_bytes()
        magic, version = touch_canvas.HEADER.unpack_from(data)
        if magic != touch_canvas.MAGIC or version != touch_canvas.FORMAT_VERSION:
            raise ValueError("not a touchscreen asset file of a known version")
        raw = zlib.decompress(data[touch_canvas.HEADER.size:])
        (length,) = struct.unpack_from("<I", raw)
        index = json.loads(raw[4:4 + length])
        blob = raw[4 + length:]
        styles, kept, masks = {}, {}, bytearray()
        for name in check_program().FONT_STYLES:
            style = index["styles"][name]
            glyphs = {}
            for char, (advance, left, top, width, height, offset) in style["glyphs"].items():
                glyphs[char] = [advance, left, top, width, height, len(masks)]
                masks += blob[offset:offset + width * height]
            styles[name] = {"size": style["size"], "kerning": style["kerning"], "glyphs": glyphs}
            kept[style["kerning"]] = index["kerning"][style["kerning"]]
    except (OSError, KeyError, ValueError, TypeError, struct.error, zlib.error) as exc:
        raise InstallerError(f"The touchscreen's glyphs are missing from the package or damaged: {exc}") from exc
    return touch_canvas.encode_assets({"styles": styles, "kerning": kept, "sprites": {}}, bytes(masks))


def ensure_supported_panel(root: Path = Path("/")) -> None:
    """Refuse an install or update on a touchscreen the VO screen can't draw on, before anything changes. A framebuffer
    that can't be read doesn't refuse."""
    from . import messages

    reason = unsupported_reason(str(root / update_screen.FRAMEBUFFER.lstrip("/")))
    if reason:
        raise InstallerError(messages.VO_SCREEN_UNSUPPORTED_PANEL.format(reason=reason))


@lru_cache(maxsize=1)
def check_source() -> str:
    """The installed check: the bundled check with the fallback screen's glyphs in it."""
    try:
        source = CHECK_PAYLOAD.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError(f"The touchscreen start check is missing from the package: {exc}") from exc
    if not source.startswith(CHECK_MARKER) or source.count(FONT_LINE) != 1:
        raise InstallerError("The touchscreen start check lacks its package marker or its glyphs' line.")
    source = source.replace(FONT_LINE, f"FONT = {base64.b64encode(font_data()).decode('ascii')!r}\n")
    compile(source, "vo_screen_check.py", "exec")
    return source


def _patch_created(current: str, desired: str, marker: str, name: str) -> str:
    if current == "" or has_marker(current, marker):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def patch_check(current: str) -> str:
    return _patch_created(current, check_source(), CHECK_MARKER, CHECK_FILE)


def patch_unit(current: str) -> str:
    return _patch_created(current, UNIT_CONTENT, UNIT_MARKER, UNIT_FILE)


def patch_fallback_unit(current: str) -> str:
    return _patch_created(current, FALLBACK_UNIT_CONTENT, FALLBACK_UNIT_MARKER, FALLBACK_UNIT_FILE)


def patch_qidi_dropin(current: str) -> str:
    return _patch_created(current, QIDI_DROPIN_CONTENT, QIDI_DROPIN_MARKER, QIDI_DROPIN_FILE)


def patch_backlight_rule(current: str) -> str:
    return _patch_created(current, BACKLIGHT_RULE_CONTENT, BACKLIGHT_RULE_MARKER, BACKLIGHT_RULE_FILE)
