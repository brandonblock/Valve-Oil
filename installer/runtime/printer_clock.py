"""The printer's 12- or 24-hour clock at uninstall: Fluidd's time format (`uiSettings.general.timeFormat` in
Moonraker's `fluidd` namespace), which Valve Oil's status service sets from the time zone while the clock follows it
(rust/vo-services/src/status/clock.rs). Its record, RECORD_FILE, says whether the clock still follows the zone and what
the service last wrote. Uninstall takes that value back when it is still there, and removes the record. A clock an
operator picked stays.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from .fs_atomic import atomic_delete

RECORD_FILE = ".vo_clock.json"
NAMESPACE = "fluidd"
KEY = "uiSettings.general.timeFormat"
TIMEOUT_SECONDS = 5


def _item_url(paths) -> str:
    parts = urllib.parse.urlsplit(paths.moonraker_url)
    prefix = parts.path.removesuffix("/printer/objects/query")
    query = urllib.parse.urlencode({"namespace": NAMESPACE, "key": KEY})
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, f"{prefix}/server/database/item", query, ""))


def _value(paths, *, urlopen) -> str | None:
    """Fluidd's time format, or None when it has none."""
    try:
        with urlopen(_item_url(paths), timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    value = ((payload.get("result") or {}) if isinstance(payload, dict) else {}).get("value")
    return value if isinstance(value, str) else None


def restore_at_uninstall(paths, *, reporter, urlopen=urllib.request.urlopen) -> None:
    """Take back the clock Valve Oil set from the time zone, while nobody has changed it, and remove the record."""
    record_path = paths.printer_data_root / RECORD_FILE
    if not record_path.is_file() or record_path.is_symlink():
        return
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = None
    wrote = record.get("wrote") if isinstance(record, dict) and record.get("follows") is True else None
    if isinstance(wrote, str):
        try:
            if _value(paths, urlopen=urlopen) == wrote:
                request = urllib.request.Request(_item_url(paths), method="DELETE")
                with urlopen(request, timeout=TIMEOUT_SECONDS):
                    pass
                reporter.line("  Took Valve Oil's 12-hour clock off Fluidd's time format.")
        except (OSError, urllib.error.URLError, ValueError) as exc:
            reporter.line(f"  Fluidd's time format wasn't put back; Moonraker didn't answer ({exc}). "
                          f"Set it in Fluidd's settings.")
    try:
        atomic_delete(record_path)
    except OSError:
        pass
