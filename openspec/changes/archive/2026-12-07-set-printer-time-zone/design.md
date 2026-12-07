# Design

## Context

- The Max 4, Plus 5, and Smart 5 all ship with `/etc/localtime -> /usr/share/zoneinfo/Etc/UTC` and `/etc/timezone` holding `Etc/UTC`. `timedatectl` is installed and NTP is synchronized (read on each printer 2026-12-07).
- `timedatectl set-timezone` asks for admin authentication as qidi (`org.freedesktop.timedate1.set-timezone` is `auth_admin_keep`). The status service already gets root without the password through `systemd-run` (`vo-common` `root.rs`), as Wi-Fi join does.
- The update window keeps its own zone in `printer_data/.vo_auto_update_settings.json` (`timezone`, `timezone_source` of `lookup`, `browser`, or `operator`). `update_window.lookup_timezone` asks ipapi.co and then worldtimeapi.org with a 5 s timeout, and `ensure_timezone` saves the answer at install when none is saved. The status service reads the same file (`status/settings.rs`) and judges the window with its own zone reader (`status/tz.rs`).
- The VO screen reads local time with `libc::localtime_r` (`format.rs`) in a static musl build. The C library reads `/etc/localtime` once and keeps it, so a zone change wouldn't show until the screen restarts.

## Goals / Non-Goals

**Goals:**
- One time zone, the printer's, used by the VO screen's clocks and by the update window.
- Operators set it from VO UI and the VO screen without a password.
- A stock printer gets the right zone from an install without anyone touching it, and never has an operator's choice overwritten.
- Uninstall leaves the printer on the zone it had.

**Non-Goals:**
- Showing VO UI's times in the printer's zone. The browser's zone stays, because that's where the operator is.
- 12-hour clocks or a locale setting.
- Setting the clock or NTP servers.

## Decisions

**The record.** A new file `printer_data/.vo_time_zone.json` holds `{"original": "<zone before Valve Oil first set it>", "zone": "<zone Valve Oil last set>", "source": "lookup" | "browser" | "operator"}`, where `lookup` is the install's lookup, `browser` a browser's zone posted with an update window or saved with one before this change, and `operator` a pick in VO UI, on the VO screen, or with `auto-update.sh --timezone`. The status reports the source as the window's `timezone_source` did, while the printer is still on the zone the record names. It's outside `config/`, which QIDI's firmware package empties. Its presence means Valve Oil has set the zone, which stops the install from ever setting it again. Every set, from the install, VO UI, the VO screen, or `auto-update.sh --timezone`, writes it, and the first one keeps `original`. Uninstall sets `original` back when the current zone differs, then deletes the file.

**The install step** (`printer_time_zone.py`) replaces `ensure_timezone` at the same point in `runner.py`, and runs only where the install may change the host. It does nothing when the record exists or the current zone (the `/etc/localtime` link's, else `/etc/timezone`'s) isn't `Etc/UTC` or `UTC`. Otherwise it takes the window's saved zone, whatever saved it, and only without one calls `lookup_timezone`. It sets the zone with `timedatectl set-timezone` through `systemd-run`, as the status service does, so no password is needed, writes the record, and drops the window's `timezone` fields. No answer means no record, so the next install or update tries again. An offline install costs at most two 5 s timeouts, as today.

**Setting from the UIs.** The status service gets `GET time-zone`, which returns the current zone, its source, and the zone list, and `POST time-zone {"zone": ...}`. Each UI works out the local times itself. The list is the zones `zone.tab` lists in the nine regions, each place once without the old names kept for compatibility, plus `Etc/UTC`, sorted, so about 400 names. Without `zone.tab` it is every zone file in those regions. It is read once and cached. The POST checks the name with `tz::zone`, runs `timedatectl set-timezone` through `AsRoot`, and writes the record. It's allowed during a print, because the zone changes no motion and nothing on the printer schedules by local time except the update window.

**The update window** reads the printer's zone. The status service and `update_window.py` both read the zone name the same way the install step does, and `tz::zone` and `zoneinfo` resolve it. `auto-update.sh --timezone` and a `timezone` posted to `auto-update` keep working. The first sets the printer's zone. The second sets it only while the printer is still on UTC with no record, so Fluidd's browser zone can't override an operator's choice.

**The VO screen's clock.** `tz.rs` moves to `vo-common` so the screen shares it. `format::local_time` converts with that zone instead of `localtime_r`. The screen keeps the parsed zone with the `/etc/localtime` link's target and modification time, and checks both every 30 s, so the clock redrawn each minute is never a minute behind, which costs one `readlink` and one `stat`, and parses again when either changes. A change from either UI then shows by the next minute, without any setting moving between processes.

**The pickers.**
- VO UI's **Settings → General** gets a Time zone row. It shows the zone and the printer's local time, has a select of the list grouped by region, and has a **Use <browser zone>** button when the browser's zone differs.
- The Updates screen's time zone line names the printer's zone and links to it. Its own **Use <zone>** button goes.
- The VO screen's **Settings → About** gets a **Time zone** row first, which opens a page. Settings → Screen has no room for another row. The page shows regions (Africa, America, Antarctica, Asia, Atlantic, Australia, Europe, Indian, Pacific, plus UTC) as buttons on the left, and the chosen region's places in a scrolling list on the right, each with its local time. Tapping a place sets it.
- The VO screen page needs a mockup approved first, in `ui/dev/vo-screen/`, as every VO screen page has had.

## Risks / Trade-offs

- **The lookup sees the public address, not the printer.** A VPN or CGNAT can place it in the wrong zone. It's what the window does today, and the operator can change it in either UI.
- **The window's zone moves to the printer.** An operator who set their window's zone from a browser gets that zone on the printer at the first install, which is what they'd want. One whose printer already isn't on UTC keeps the printer's zone, which may differ from the window's old zone, and the window moves with it. The changelog says so.
- **Uninstall restores a zone the operator later chose in VO UI.** Uninstall puts the printer back as QIDI shipped it, the same as other host changes.
- **Logs.** Moonraker and Klipper write local times in some logs, which will switch zone mid-file at the change. The support bundle gains the printer's zone and the record, so a reader knows which zone a log's times are in.
