# Proposal

## Why

QIDI's firmware leaves every printer on `Etc/UTC` (checked on the Max 4, Plus 5, and Smart 5), and nothing in Valve Oil changes it. So the VO screen's clock, its standby clock, and its "done at" times are in UTC, and an operator can't fix that from either UI. Separately, the update window keeps a time zone of its own, looked up at install or saved from a browser, which makes two settings for one fact.

## What Changes

- The printer's time zone becomes a setting operators can change. VO UI's **Settings → General** gets a time zone picker with the printer's current local time and a button to use the browser's zone. The VO screen's **Settings → About** gets a **Time zone** row that opens a page of regions beside the chosen region's places.
- The status service sets the zone as root (`timedatectl set-timezone` through `systemd-run`, as joining Wi-Fi gets root) and lists the zones the printer knows.
- An install or update on a printer that is still on UTC, where Valve Oil hasn't set the zone before, sets it once. It uses the update window's saved zone when an operator or browser chose one, and otherwise looks the printer's public address up (ipapi.co, then worldtimeapi.org, as the update window's lookup does today). A failed lookup changes nothing and is tried again at the next install or update. A printer already on another zone keeps it.
- **BREAKING (operator-visible):** the update window is read in the printer's zone. The window's own saved time zone is no longer used after the install that moves it to the printer. `auto-update.sh --timezone` sets the printer's zone. A `timezone` posted with a window, as Fluidd and VO UI's Updates screen post it, sets the printer's zone only while the printer is still on UTC.
- The VO screen follows a zone change at the next minute without restarting.
- Uninstall puts back the zone the printer had before Valve Oil first set it.
- VO UI keeps showing times in the browser's zone.

## Capabilities

### New Capabilities
- `printer-time-zone`: the printer's system time zone, how operators set it from VO UI and the VO screen, how an install sets it once, and how uninstall restores it.

### Modified Capabilities
- `installer-lifecycle`: the update window is read in the printer's time zone, and the window's own looked-up time zone is replaced by the printer's (requirement "Safe unattended updates", scenarios on the update window and its time zone).

## Impact

- `installer/runtime/update_window.py`, `runner.py`, `cli.py`, `uninstall.py`, and a new module for the printer's zone with its record file in `printer_data`.
- `rust/vo-services/src/status/` (zone list, setting the zone, the window read in the printer's zone), with `tz.rs` moved to `vo-common` so the VO screen can share it.
- `rust/crates/vo-screen/` (local time from the shared zone code, the Settings row and picker), and the committed `vo-services` build.
- `ui/` (Settings → General picker, the Updates screen's time zone text, translations).
- Docs: `docs/vo-screen.md`, `docs/valve-oil-ui.md`, the update window docs, and the changelog.
