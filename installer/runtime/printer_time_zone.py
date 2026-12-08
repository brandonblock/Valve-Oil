"""The printer's system time zone: reading it, setting it once at install, and putting it back at uninstall.

QIDI's firmware leaves every printer on Etc/UTC. An install or update sets the zone only while the printer is still on
UTC and Valve Oil never set it (RECORD_FILE is absent): from the zone a browser or `auto-update.sh --timezone` saved
for the update window before the window was read in the printer's zone, else from a lookup of the printer's public
address (TIMEZONE_LOOKUPS). Valve Oil UI and the VO screen set it through the status service
(rust/vo-services/src/status/time_zone.rs), and `auto-update.sh --timezone` through set_zone; each writes RECORD_FILE,
whose `original` is the zone before Valve Oil first set it, which uninstall puts back.

The zone is the one /etc/localtime links to, as `timedatectl set-timezone` makes it, else the name in /etc/timezone.
It's set as root through systemd-run, which QIDI's firmware lets the qidi user start without a password. Under a test's
stand-in for / (VO_SYSTEM_ROOT) the link is made there instead.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .fs_atomic import atomic_delete, atomic_write_text

RECORD_FILE = ".vo_time_zone.json"
SYSTEM_ROOT_ENV = "VO_SYSTEM_ROOT"  # system_optimizations.SYSTEM_ROOT_ENV: a test's stand-in for /
LOCALTIME = "/etc/localtime"
TIMEZONE = "/etc/timezone"
ZONEINFO = "/usr/share/zoneinfo"
UTC = "Etc/UTC"
UTC_NAMES = ("Etc/UTC", "UTC")
# The install's lookup, a browser's zone sent with an update window, or an operator's pick.
SOURCES = ("lookup", "browser", "operator")
# The update window's own zone, kept in its settings file until the install that moves it to the printer.
WINDOW_SETTINGS_FILE = ".vo_auto_update_settings.json"
# Each answers the printer's public address with its IANA timezone: ipapi.co as a bare name, worldtimeapi.org as JSON.
TIMEZONE_LOOKUPS = ("https://ipapi.co/timezone/", "https://worldtimeapi.org/api/ip")
LOOKUP_TIMEOUT_SECONDS = 5
SET_TIMEOUT_SECONDS = 30
SYSTEMD_RUN = ("systemd-run", "--quiet", "--wait", "--pipe", "--collect", "--property=KillMode=process")
_ZONE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+){0,2}$")

RunFn = Callable[..., subprocess.CompletedProcess]


class TimeZoneError(ValueError):
    pass


@dataclass(frozen=True)
class Record:
    original: str
    zone: str
    source: str


def zone(name: str | None):
    """The tzinfo for an IANA name the printer's zone database knows, or None."""
    if not isinstance(name, str) or not _ZONE_NAME.match(name):
        return None
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # ZoneInfoNotFoundError, ValueError, or no tzdata at all
        return None


def system_root(environ=None) -> Path:
    return Path((os.environ if environ is None else environ).get(SYSTEM_ROOT_ENV, "/"))


def _at(root: Path, absolute: str) -> Path:
    return Path(absolute) if root == Path("/") else root / absolute.lstrip("/")


def name_from_link(target: str) -> str | None:
    """The zone an /etc/localtime link's target names: what follows its last `zoneinfo/`, without posix/ or right/."""
    if "zoneinfo/" not in target:
        return None
    name = target.rsplit("zoneinfo/", 1)[1]
    for prefix in ("posix/", "right/"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name if zone(name) is not None else None


def current_zone(root: Path | None = None) -> str | None:
    """The printer's zone: the /etc/localtime link's, else /etc/timezone's, when the printer knows it."""
    root = system_root() if root is None else root
    try:
        name = name_from_link(os.readlink(_at(root, LOCALTIME)))
    except OSError:
        name = None
    if name is not None:
        return name
    try:
        name = _at(root, TIMEZONE).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return name if zone(name) is not None else None


def is_utc(name: str | None) -> bool:
    return name is None or name in UTC_NAMES


def record_path(paths) -> Path:
    return paths.printer_data_root / RECORD_FILE


def load_record(paths) -> Record | None:
    path = record_path(paths)
    try:
        if path.is_symlink():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    original, name, source = payload.get("original"), payload.get("zone"), payload.get("source")
    if not (isinstance(original, str) and _ZONE_NAME.match(original) and isinstance(name, str) and source in SOURCES):
        return None
    return Record(original=original, zone=name, source=source)


def source(paths, name: str | None) -> str | None:
    """Where the printer's zone came from, while it's still the zone Valve Oil last set."""
    record = load_record(paths)
    return record.source if record is not None and name is not None and record.zone == name else None


def unset(paths, root: Path | None = None) -> bool:
    """Whether the printer is on UTC and Valve Oil never set its zone."""
    return is_utc(current_zone(root)) and not record_path(paths).exists()


def _apply(name: str, *, root: Path, run: RunFn) -> None:
    if root != Path("/"):
        link = _at(root, LOCALTIME)
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(f"{ZONEINFO}/{name}")
        _at(root, TIMEZONE).write_text(name + "\n", encoding="utf-8")
        return
    try:
        result = run([*SYSTEMD_RUN, "timedatectl", "set-timezone", name], stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=SET_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError) as exc:
        raise TimeZoneError(f"timedatectl couldn't run: {exc}") from None
    if result.returncode != 0:
        output = (result.stdout or "").strip().splitlines()
        raise TimeZoneError(output[-1] if output else f"timedatectl exited with {result.returncode}")


def set_zone(paths, name: str, *, source: str, root: Path | None = None, run: RunFn = subprocess.run) -> None:
    """Set the printer's zone to `name` and record it, keeping the record's `original`."""
    if zone(name) is None:
        raise TimeZoneError(f"{name} isn't a time zone this printer knows; use an IANA name such as America/Chicago.")
    root = system_root() if root is None else root
    before = current_zone(root) or UTC
    _apply(name, root=root, run=run)
    record = load_record(paths)
    payload = {"original": record.original if record is not None else before, "zone": name, "source": source}
    atomic_write_text(record_path(paths), json.dumps(payload, sort_keys=True, indent=2) + "\n", mode=0o644)


# ---- the install's one setting ----------------------------------------------------------------------------------------


def lookup_timezone(*, urlopen=urllib.request.urlopen) -> str | None:
    """The printer's timezone as a geolocation service places its public address, or None when none answers with one
    the printer knows."""
    for url in TIMEZONE_LOOKUPS:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "valve-oil-installer"})
            with urlopen(request, timeout=LOOKUP_TIMEOUT_SECONDS) as response:
                body = response.read()[:4096].decode("utf-8", errors="replace").strip()
        except Exception:  # a lookup that fails in any way leaves the zone alone; it never fails the install
            continue
        name = body
        if body.startswith("{"):
            try:
                payload = json.loads(body)
            except ValueError:
                continue
            name = payload.get("timezone") if isinstance(payload, dict) else None
        if zone(name) is not None:
            return name
    return None


def _window_zone(paths) -> tuple[str | None, str | None, dict | None]:
    """The zone the update window's settings still hold, its source, and the settings, from before the window was
    read in the printer's zone."""
    path = paths.printer_data_root / WINDOW_SETTINGS_FILE
    try:
        if path.is_symlink():
            return None, None, None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None, None
    if not isinstance(payload, dict):
        return None, None, None
    name, origin = payload.get("timezone"), payload.get("timezone_source")
    if zone(name) is None or origin not in SOURCES:
        return None, None, payload
    return name, origin, payload


def _drop_window_zone(paths, payload: dict | None) -> None:
    if not payload or not ({"timezone", "timezone_source"} & set(payload)):
        return
    kept = {key: value for key, value in payload.items() if key not in ("timezone", "timezone_source")}
    try:
        atomic_write_text(paths.printer_data_root / WINDOW_SETTINGS_FILE,
                          json.dumps(kept, sort_keys=True, indent=2) + "\n", mode=0o644)
    except OSError:
        pass


def settle_at_install(paths, *, reporter, environ, run: RunFn = subprocess.run,
                      urlopen=urllib.request.urlopen) -> None:
    """At install or update: set the zone while the printer is on UTC and Valve Oil never set it, from the update
    window's saved zone (a browser's, an operator's, or an earlier install's lookup), else a new lookup. A printer on any other zone,
    or one Valve Oil set, is left alone, and so is the window's saved zone, which goes once the printer has a zone."""
    root = system_root(environ)
    name, origin, payload = _window_zone(paths)
    if not unset(paths, root):
        _drop_window_zone(paths, payload)
        return
    if name is None:
        name, origin = lookup_timezone(urlopen=urlopen), "lookup"
    where = {"operator": "the zone set for the update window",
             "browser": "the browser's zone saved with the update window"}.get(origin, "the printer's internet address")
    if name is None:
        reporter.line("Couldn't look up this printer's time zone, so it stays on UTC. "
                      "Set it in Valve Oil UI's Settings or on the touchscreen.")
        return
    try:
        set_zone(paths, name, source=origin, root=root, run=run)
    except (OSError, TimeZoneError) as exc:
        reporter.line(f"Couldn't set this printer's time zone to {name}: {exc}")
        return
    _drop_window_zone(paths, payload)
    reporter.line(f"Time zone: {name}, from {where}.")


def restore_at_uninstall(paths, *, reporter, environ, run: RunFn = subprocess.run) -> None:
    """Put back the zone the printer had before Valve Oil first set it, and remove the record."""
    record = load_record(paths)
    if record is not None:
        root = system_root(environ)
        current = current_zone(root) or UTC
        if current != record.original and zone(record.original) is not None:
            try:
                _apply(record.original, root=root, run=run)
                reporter.line(f"Time zone put back to {record.original}.")
            except (OSError, TimeZoneError) as exc:
                reporter.line(f"Couldn't put the time zone back to {record.original}: {exc}")
    try:
        atomic_delete(record_path(paths))
    except OSError:
        pass
