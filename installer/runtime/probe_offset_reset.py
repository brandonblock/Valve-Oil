"""Puts a changed probe Z offset back to QIDI's stock value, once per printer, and records it for the operator to see.

QIDI's printers probe with the nozzle's load cell (`[probe_air]`), and its `z_offset` is a factory value. Operators set
how high the nozzle prints with the print Z offset that QIDI's macros save in saved_variables.cfg. Valve Oil UI's Tune
once offered PROBE_CALIBRATE, which changed the probe's offset instead, so the two drifted apart.

The first install that has this step looks at the offset Klipper uses. Klipper reads the option in printer.cfg's
`[probe_air]` and drops a SAVE_CONFIG block's copy of it (configfile.py's _strip_duplicates), so that is the one, and
the block's only when the section has none. The install leaves the stock printer.cfg's value in the section's option
and none in the block. Only when the offset Klipper used differed from the stock value is that a reset the operator
has to see. A stock value in the block, with the section's line commented out by SAVE_CONFIG, just moves back up.

Either way it writes NOTICE_FILE in printer_data, which says the check ran and, after a reset, what changed and
whether the operator has acknowledged it. It sits outside config/, which a QIDI firmware update empties, so the check
runs once. Valve Oil's Klipper module vo_probe_offset_notice (installer/klipper/extras/probe_offset_notice.py) reads
it, keeps prints from starting until the operator acknowledges the reset, and records that here.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import klipper_cfg

NOTICE_FILE = ".vo_probe_offset_reset.json"
SECTION = "probe_air"
OPTION = "z_offset"
SCHEMA_VERSION = 1
# A body line SAVE_CONFIG commented out because the block took over the option: "#" in front of the original line.
COMMENTED_OPTION = re.compile(r"^#\s*z_offset\s*[:=]")
BLOCK_PREFIX = "#*#"


@dataclass(frozen=True)
class Reset:
    old: float
    stock: float


def notice_path(printer_data_root: Path) -> Path:
    return printer_data_root / NOTICE_FILE


def checked(printer_data_root: Path) -> bool:
    """Whether an earlier install already ran the check on this printer."""
    return notice_path(printer_data_root).exists()


def stock_offset(stock_printer_cfg: str) -> str | None:
    try:
        return klipper_cfg.option_value(stock_printer_cfg, SECTION, OPTION)
    except klipper_cfg.TargetResolutionError:
        return None


def plan(text: str, stock: str) -> tuple[str, Reset | None]:
    """printer.cfg with the probe offset at `stock` in `[probe_air]` and none in the SAVE_CONFIG block, and a Reset
    only when the offset Klipper used wasn't the stock value. A stock value in the block moves up to the section
    without a Reset, as does a block copy Klipper ignored. The text comes back unchanged when it's already so, or isn't
    laid out as QIDI's is."""
    try:
        stock_value = float(stock)
        body = _body_value(text)
    except (ValueError, klipper_cfg.TargetResolutionError):
        return text, None
    block_index = _block_option_index(text)
    if body is not None:
        old = body
    elif block_index is not None:
        old = _value(text.splitlines()[block_index].removeprefix(BLOCK_PREFIX))
    else:
        return text, None
    try:
        old_value = float(old)
    except ValueError:
        return text, None
    changed = abs(old_value - stock_value) >= 1e-9
    if not changed and body is not None and block_index is None:
        return text, None
    lines = text.splitlines(keepends=True)
    if block_index is not None:
        _remove_block_option(lines, block_index)
    text = "".join(lines)
    if body is None:
        text = _restore_commented(text, stock)
    elif changed:
        text = klipper_cfg.set_option_value(text, SECTION, OPTION, stock)
    return text, Reset(old=old_value, stock=stock_value) if changed else None


def notice_text(reset: Reset | None) -> str:
    """NOTICE_FILE's contents for what the check found."""
    record: dict = {"schema_version": SCHEMA_VERSION, "reset": reset is not None}
    if reset is not None:
        record.update({"from": reset.old, "to": reset.stock, "acknowledged": False})
    return json.dumps(record, indent=2) + "\n"


def _body_value(text: str) -> str | None:
    """The section's option in printer.cfg's regular config, None when the section has none."""
    value = klipper_cfg.option_value(text, SECTION, OPTION, absent_ok=True)
    return None if value == klipper_cfg.OPTION_ABSENT else value


def _value(line: str) -> str:
    """An option line's value, without its name and any comment, as Klipper reads it."""
    value = re.split(r"[:=]", line, maxsplit=1)[1]
    return re.split(r"\s[#;]", value, maxsplit=1)[0].strip()


def _block_option_index(text: str) -> int | None:
    """The line of the option in the SAVE_CONFIG block's copy of the section, if it has one."""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == klipper_cfg.AUTOSAVE_HEADER)
    except StopIteration:
        return None
    section = None
    for index in range(start + 1, len(lines)):
        content = lines[index].removeprefix(BLOCK_PREFIX).strip()
        if content.startswith("["):
            section = content[1:].split("]", 1)[0].strip()
        elif section == SECTION and re.match(r"z_offset\s*[:=]", content, re.IGNORECASE):
            return index
    return None


def _remove_block_option(lines: list[str], index: int) -> None:
    """Remove the block's option, and the section with it when that was its only option."""
    del lines[index]
    header = index - 1
    while header > 0 and not lines[header].removeprefix(BLOCK_PREFIX).strip():
        header -= 1
    if lines[header].removeprefix(BLOCK_PREFIX).strip() != "[%s]" % SECTION:
        return
    following = lines[index].removeprefix(BLOCK_PREFIX).strip() if index < len(lines) else "["
    if following and not following.startswith("["):
        return
    # The section header and the "#*#" separator line before it.
    start = header - 1 if header > 0 and lines[header - 1].strip() == BLOCK_PREFIX else header
    del lines[start:index]


def _restore_commented(text: str, stock: str) -> str:
    """The section's option, which SAVE_CONFIG commented out when it moved it to the block, back in place at `stock`,
    or added when there's no such line."""
    lines = text.splitlines(keepends=True)
    section = klipper_cfg.resolve_unique_section(text, SECTION)
    for index in range(section.header_index + 1, section.end_index):
        if COMMENTED_OPTION.match(lines[index]):
            newline = "\r\n" if lines[index].endswith("\r\n") else "\n" if lines[index].endswith("\n") else ""
            lines[index] = "%s: %s%s" % (OPTION, stock, newline)
            return "".join(lines)
    return klipper_cfg.set_option_value(text, SECTION, OPTION, stock, add_missing=True)
