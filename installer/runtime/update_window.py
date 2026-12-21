"""When automatic updates may run, the time zone they're read in, and keeping the chamber light off through them.

The settings file in printer_data (outside config/, which QIDI's firmware package empties) holds the update window, whole
hours from `start` up to `end` that wrap past midnight when `end` is earlier. Without a window an enrolled check acts at
any hour, as before windows existed. The window is read in the printer's own time zone (printer_time_zone.py), which an
install sets once while the printer is still on UTC, and operators set from Valve Oil UI, the touchscreen, or
auto-update.sh --timezone. Before that, the file kept a zone of its own (`timezone`, `timezone_source`); the install
that moves it to the printer removes it. The status service (rust/vo-services/src/status/settings.rs) reads and writes
the same file.

The same file holds how often the update check asks GitHub for a new release (`check_hours`, CHECK_HOURS). The check
itself still runs hourly; a run before that time reuses what GitHub last answered (auto_update.release_check_due).

The light hold: an automatic run that is about to restart Klipper, install, or start a firmware update while the
chamber light is off writes LIGHTS_HOLD_FILE, and until it expires vo_update_lights (installer/klipper/extras/
update_lights.py) turns the light off again whenever Klipper starts, as the stock `[output_pin caselight]` starts it on.
It expires on its own (LIGHTS_HOLD_SECONDS) because a QIDI firmware update and the reboot an install schedules end after
the run that started them.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from . import printer_time_zone, safety
from .errors import PrinterStateError
from .fs_atomic import atomic_delete, atomic_write_text

SETTINGS_FILE = ".vo_auto_update_settings.json"
LIGHTS_HOLD_FILE = ".vo_update_lights_hold.json"
# A QIDI firmware update with its board flashes and the reboot after it take well under this.
LIGHTS_HOLD_SECONDS = 3 * 3600
# The printer's zone and where it came from (printer_time_zone.SOURCES).
zone = printer_time_zone.zone
# How often a run may ask GitHub for a new release, in hours: every hour, 6 hours, 12 hours, a day, a week, or 30 days.
CHECK_HOURS = (1, 6, 12, 24, 168, 720)
DEFAULT_CHECK_HOURS = 6
_WINDOW_ARGUMENT = re.compile(r"^(\d{1,2})(?::00)?-(\d{1,2})(?::00)?$")


class UpdateWindowError(ValueError):
    pass


@dataclass(frozen=True)
class Window:
    start: int
    end: int

    def contains(self, hour: int) -> bool:
        if self.start < self.end:
            return self.start <= hour < self.end
        return hour >= self.start or hour < self.end

    def label(self) -> str:
        return f"{self.start:02d}:00–{self.end:02d}:00"


@dataclass(frozen=True)
class Settings:
    window: Window | None = None
    # The printer's zone, None for UTC, and where Valve Oil got it while it's still the zone Valve Oil set.
    timezone: str | None = None
    timezone_source: str | None = None
    check_hours: int = DEFAULT_CHECK_HOURS

    def zone_label(self) -> str:
        return self.timezone if self.timezone and zone(self.timezone) is not None else "UTC"

    def in_window(self, now: datetime | None = None) -> bool:
        if self.window is None:
            return True
        moment = (now or datetime.now(dt_timezone.utc)).astimezone(zone(self.timezone) or dt_timezone.utc)
        return self.window.contains(moment.hour)

    def window_label(self) -> str:
        return "any time" if self.window is None else f"{self.window.label()} {self.zone_label()}"


def window_from(value) -> Window | None:
    """{"start": h, "end": h} as saved or posted; None for null. Raises UpdateWindowError for anything else."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"start", "end"}:
        raise UpdateWindowError('Expected {"start": <hour>, "end": <hour>} or null.')
    start, end = value["start"], value["end"]
    if any(isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23 for hour in (start, end)):
        raise UpdateWindowError("The window's hours must be whole hours from 0 to 23.")
    if start == end:
        raise UpdateWindowError("The window must start and end at different hours.")
    return Window(start, end)


def parse_window_argument(text: str) -> Window | None:
    """auto-update.sh --window: "any", or start-end hours such as 2-5 or 22:00-04:00."""
    if text.strip().lower() == "any":
        return None
    match = _WINDOW_ARGUMENT.match(text.strip())
    if not match:
        raise UpdateWindowError("Give the window as start-end hours, such as 2-5 or 22-4, or as any.")
    return window_from({"start": int(match.group(1)), "end": int(match.group(2))})


def settings_path(paths) -> Path:
    return paths.printer_data_root / SETTINGS_FILE


def _saved(paths) -> dict:
    path = settings_path(paths)
    try:
        if path.is_symlink():
            return {}
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def load_settings(paths, root: Path | None = None) -> Settings:
    saved = _saved(paths)
    try:
        window = window_from(saved.get("window"))
    except UpdateWindowError:
        window = None
    # The status service checks a posted value; anything else reads as the default.
    check_hours = saved.get("check_hours")
    if type(check_hours) is not int or check_hours not in CHECK_HOURS:
        check_hours = DEFAULT_CHECK_HOURS
    name = printer_time_zone.current_zone(root)
    return Settings(window=window, timezone=name, timezone_source=printer_time_zone.source(paths, name),
                    check_hours=check_hours)


def set_window(paths, window: Window | None) -> Settings:
    # A zone the file still holds stays for the install that moves it to the printer.
    payload = {key: value for key, value in _saved(paths).items() if key in ("timezone", "timezone_source", "check_hours")}
    payload["window"] = None if window is None else {"start": window.start, "end": window.end}
    atomic_write_text(settings_path(paths), json.dumps(payload, sort_keys=True, indent=2) + "\n", mode=0o644)
    return load_settings(paths)


def set_timezone(paths, name: str, *, source: str, run=subprocess.run) -> Settings:
    """The printer's zone, which the window is read in (auto-update.sh --timezone)."""
    try:
        printer_time_zone.set_zone(paths, name, source=source, run=run)
    except printer_time_zone.TimeZoneError as exc:
        raise UpdateWindowError(str(exc)) from None
    return load_settings(paths)


def remove_settings(paths) -> None:
    for path in (settings_path(paths), lights_hold_path(paths)):
        try:
            atomic_delete(path)
        except OSError:
            pass


# ---- the chamber light ----------------------------------------------------------------------------------------------


def lights_hold_path(paths) -> Path:
    return paths.printer_data_root / LIGHTS_HOLD_FILE


def hold_lights_if_off(paths, *, urlopen=urllib.request.urlopen, clock=time.time) -> bool:
    """Before an automatic run changes the printer: when the chamber light is off, keep it off through the Klipper
    starts that follow. Returns whether it wrote the hold. A light that is on, or can't be read, is left to Klipper."""
    try:
        status = safety.query_objects(paths.moonraker_url, ("output_pin caselight",), timeout=5, urlopen=urlopen)
        value = status["output_pin caselight"]["value"]
    except (PrinterStateError, KeyError, TypeError):
        return False
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != 0:
        return False
    try:
        atomic_write_text(lights_hold_path(paths), json.dumps({"until": int(clock()) + LIGHTS_HOLD_SECONDS}) + "\n",
                          mode=0o644)
    except OSError:
        return False
    return True


def release_lights(paths) -> None:
    """An automatic run that held the light and then changed nothing."""
    try:
        atomic_delete(lights_hold_path(paths))
    except OSError:
        pass
