#!/usr/bin/python3 -IS
# vo:login-banner
"""Valve Oil's header for the SSH and console login message, in place of QIDI's.

Installed by Valve Oil as /etc/update-motd.d/10-valve-oil-header (installer/runtime/login_banner.py). PAM's pam_motd
runs the scripts in /etc/update-motd.d at each login, as root, and shows what they print. QIDI's 10-mks-header, which
draws "QIDI TECH" and a warranty notice, is switched off through /etc/default/armbian-motd, which it reads; the
kernel line and system figures from QIDI's other scripts follow this header as before.

It draws the Valve Oil logo in half-block characters and 256 colours, then the installed release, the printer, its
QIDI firmware, the Klipper running, and the addresses of Valve Oil UI and Fluidd. Every figure comes from a file
Valve Oil keeps in printer_data, and one it can't read is left out; the logo is always drawn.
"""
import json
import subprocess
import sys

PRINTER_DATA = "/home/qidi/printer_data"
STATUS_FILE = ".vo_status.json"
KLIPPER_STATUS_FILE = ".vo_klipper_status.json"
KLIPPERS = {"valve_oil": "Valve Oil's Klipper", "qidi": "QIDI's Klipper"}

# The logo, two pixel rows to a line of text: K the lettering and the drum, R red, O oil.
LOGO = (
    "  ..RRRRRR..    KKK....KKK......KKKK......KKK........KKK....KKK..KKKKKKKKK",
    "  .RRRRRRRR.    KKK....KKK.....KKKKKK.....KKK........KKK....KKK..KKKKKKKKK",
    "  .RRRRRRRR.    KKK....KKK.....KKKKKK.....KKK........KKK....KKK..KKK......",
    "  ....KK....    .KKK..KKK.....KKKRRKKK....KKK.........KKK..KKK...KKK......",
    "  ....KK....    .KKK..KKK.....KKKRRKKK....KKK.........KKK..KKK...KKKKKKKK.",
    "  .OOOOOOOO.    .KKK..KKK....KKKRRRRKKK...KKK.........KKK..KKK...KKKKKKKK.",
    "  OOOOOOOOOO    ..KKKKKK.....KKKRRRRKKK...KKK..........KKKKKK....KKK......",
    "  KKKKKKKKKK    ..KKKKKK....KKKRRRRRRKKK..KKK..........KKKKKK....KKK......",
    "  OOOOOOOOOO    ...KKKK.....KKKKKKKKKKKK..KKKKKKKKK.....KKKK.....KKKKKKKKK",
    "  KKKKKKKKKK    ...KKKK.....KKKKKKKKKKKK..KKKKKKKKK.....KKKK.....KKKKKKKKK",
    "  KKKKKKKKKK",
    "  KKKKKKKKKK",
    "  KKKKKKKKKK    .....KK.......KKK..KKK",
    "  KKKKKKKKKK    ....KKKK......KKK..KKK",
    "  OOOOOOOOOO    ...KKKKKK.....KKK..KKK",
    "  KKKKKKKKKK    ..KKKKKKKK....KKK..KKK",
    "  .KKKKKKKK.    .KKKKOOKKKK...KKK..KKK",
    "  ..........    KKKKOOOOKKKK..KKK..KKK",
    "  ....OO....    KKKOOOOOOKKK..KKK..KKK",
    "  ...OOOO...    KKKOOOOOOKKK..KKK..KKK",
    "  ..OOOOOO..    .KKKOOOOKKK...KKK..KKKKKKKKK",
    "  ...OOOO...    ..KKKKKKKK....KKK..KKKKKKKKK",
)
COLOURS = {"K": 254, "R": 167, "O": 215}
RESET, BOLD, DIM, LINK = "\033[0m", "\033[1m", "\033[2m", "\033[38;5;215m"


def logo_lines(grid=LOGO):
    width = max(len(row) for row in grid)
    rows = [row.ljust(width, ".") for row in grid]
    if len(rows) % 2:
        rows.append("." * width)
    lines = []
    for top_row, bottom_row in zip(rows[0::2], rows[1::2]):
        text, current = "", None
        for top, bottom in zip(top_row, bottom_row):
            top, bottom = COLOURS.get(top), COLOURS.get(bottom)
            if top is None and bottom is None:
                code, char = RESET, " "
            elif top is None:
                code, char = f"\033[0;38;5;{bottom}m", "▄"
            elif bottom is None or top == bottom:
                code, char = f"\033[0;38;5;{top}m", "▀" if bottom is None else "█"
            else:
                code, char = f"\033[0;38;5;{top};48;5;{bottom}m", "▀"
            if code != current:
                text, current = text + code, code
            text += char
        lines.append(text.rstrip() + RESET)
    return lines


def _read_json(name, printer_data):
    try:
        with open(f"{printer_data}/{name}", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _text(value):
    return value if isinstance(value, str) and value and value.isprintable() else None


def address():
    """The printer's first IPv4 address, leaving out link-local ones, or None."""
    try:
        result = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    for candidate in result.stdout.split():
        parts = candidate.split(".")
        if len(parts) == 4 and all(part.isdigit() for part in parts) and not candidate.startswith("169.254."):
            return candidate
    return None


def info_lines(printer_data=PRINTER_DATA, ip=None):
    status = _read_json(STATUS_FILE, printer_data)
    release = status.get("release") if isinstance(status.get("release"), dict) else {}
    printer = status.get("printer") if isinstance(status.get("printer"), dict) else {}
    version = _text(release.get("installed"))
    details = []
    name = _text(printer.get("name"))
    if name:
        details.append(name)
    firmware = _text(printer.get("firmware"))
    if firmware:
        # Recorded with the printer's key prefix, such as "smart5-01.01.02.01".
        printer_id = _text(printer.get("id"))
        if printer_id and firmware.startswith(f"{printer_id}-"):
            firmware = firmware[len(printer_id) + 1:]
        details.append(f"firmware {firmware}")
    klipper = KLIPPERS.get(_read_json(KLIPPER_STATUS_FILE, printer_data).get("running"))
    if klipper:
        details.append(klipper)
    title = f"{BOLD}Valve Oil {version}{RESET}" if version else f"{BOLD}Valve Oil{RESET}"
    lines = [f"  {title}   {DIM}{' · '.join(details)}{RESET}" if details else f"  {title}"]
    if ip:
        lines.append(f"  {DIM}Valve Oil UI{RESET}  {LINK}http://{ip}/{RESET}")
        lines.append(f"  {DIM}Fluidd{RESET}        {LINK}http://{ip}/fluidd/{RESET}")
    return lines


def main():
    out = sys.stdout
    out.write("\n".join(logo_lines()) + "\n\n")
    try:
        lines = info_lines(ip=address())
    except Exception:  # The login message never shows a traceback.
        lines = [f"  {BOLD}Valve Oil{RESET}"]
    out.write("\n".join(lines) + "\n\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
