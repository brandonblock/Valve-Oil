# Design

## Context

Today's USB path has four stages.

1. QIDI's app's Offline Update lists `QD_Update/<prefix>ValveOil_<label>.zip`, empties `/home/qidi/update`, unzips the zip there, and `dpkg -i`s the hand-off package as root with Klipper and Moonraker stopped.
2. The package's `postinst` (`installer/usb/postinst`) puts QIDI's update folder back, copies `valve-oil/valve-oil.tar.gz` from the drive to `~/.cache/valve-oil/usb/`, checks it against the zip's pin (`valve-oil-restore/valve-oil.tar.gz.sha256`), writes the hand-off status (`~/.cache/valve-oil/usb/restore`), and starts `launch.sh launch` in a transient unit.
3. `launch.sh` waits for QIDI's app to restart, stops it, and draws `starting.png`. It then purges the package record, gives the printer's user sudo for the unit's life, unpacks the bundle to `~/valve-oil`, waits for Klipper, and execs `bootstrap.py usb --drive <mount>`.
4. `usb_install.Session` takes the stopped app over through `install_screen.held(stopped_marker=...)`, runs the screens and `cli._install`, and starts the chosen app when it ends (`touchscreen.START_SHELL`).

With the VO screen chosen, stage 1 never happens. Stages 2 to 4 need no QIDI app, except that `launch.sh` waits for one to restart.

The VO screen already starts root work through vo-status. Update now, Uninstall, and the screen switch are jobs (`rust/vo-services/src/status/jobs.rs`) run `AsRoot`, followed through records in `~/.cache/valve-oil/status/`. `vo_usb_mount.py` mounts the one drive at `printer_data/gcodes/USB` (vfat with `uid=qidi`), so vo-status can read it without root. The zip is a plain, unencrypted zip (`scripts/usb_drive_image.py`).

## Goals / Non-Goals

**Goals**
- An operator with the VO screen on the touchscreen updates or installs from Valve Oil's USB drive without switching apps, network, or SSH.
- The same session, screens, and safeguards as the Offline Update path, with refusals before anything stops.
- QIDI's update folder is never emptied on this path.

**Non-Goals**
- QIDI's own SOC packages from a drive (user decision 2026-12-09). They still go through QIDI's app.
- Starting it from VO UI (user decision 2026-12-09). VO UI only shows the install's progress, as it does for any install.
- A pop-up when a drive is inserted. The offer lives in Settings → Updates, as QIDI's lives under Firmware.
- Changing the Offline Update path, apart from ending on the chosen app, which `usb_install` already does.

## Decisions

### D1. The drive's release must be the installed one or newer
The installed release starts the session, and the drive's release runs it. Requiring drive ≥ installed has three effects. First, the drive's installer always knows the VO screen and this start path. Second, older drives, including every one made before this change, are refused with a reason instead of misbehaving. Third, a downgrade from the touchscreen isn't possible, which avoids leaving a VO screen choice that the older release doesn't know. An equal release is allowed, for Change settings, Install again, and Restore a backup. Versions compare as `YY.MM.DD.N` numbers.

### D2. The zip that matches the bundle is the one used
A drive can hold stale zips beside a newer bundle, as in #576, where the old zip's pin rejected the new bundle. vo-status looks at every `QD_Update/<prefix>ValveOil_*.zip` with this printer's prefix (from `installer/package.yaml`). It reads `valve-oil-restore/printer` and the pin from each, and uses the one whose pin matches `valve-oil/valve-oil.tar.gz`. With none matching, the offer is replaced by "This drive mixes Valve Oil releases. Empty its QD_Update folder and extract the USB download again." The release shown is that zip's label.

Hashing the bundle costs a few seconds of CPU on these boards. vo-status hashes it once per drive (keyed by the mount's device, the bundle's size, and its mtime) at the lowest CPU and disk priority, only while the printer is idle and only when asked for status. During a print it reports the drive as present without a release, since the install is refused then anyway.

### D3. A status-service job starts it, and the installed runtime stages it
`POST api/usb-install` (body: the zip name vo-status reported) starts a job of the new kind `usb_install`, as root, with the same busy and run-in-progress refusals as Update now plus D1 and D2. The job runs the installed release's `bootstrap.py usb-start --drive <mount> --zip <name>`, a new module (`installer/runtime/usb_start.py`). The module does these steps.

1. Checks again, as root, everything vo-status checked, since the drive can change between status and start.
2. Copies the bundle to `~/.cache/valve-oil/usb/valve-oil.tar.gz` and checks it against the pin, as `postinst`'s `copy_bundle` does.
3. Copies `launch.sh`, `update_screen.py`, and `starting.png` from the zip to `/run/valve-oil-usb/`.
4. Writes the hand-off status with `result=untouched` and the printer, so the session knows its printer and its start path.
5. Starts the zip's `launch.sh start <printer_data> <drive> <sha256>` in a transient unit with `launch.sh cleanup` as its `ExecStopPost`, as `postinst` does.

`launch.sh start` is a new mode of the drive's launcher. It is `launch` without `wait_for_touchscreen` and `purge_handoff_package`. `show_starting_screen` stops whichever app runs, writes the stopped marker, and draws `starting.png`. Klipper is normally ready already, so `wait_for_klipper` returns at once. Its `fail` already starts the chosen app and copies the log to the drive.

Using the drive's `launch.sh` instead of a launcher of the installed release keeps one launcher for both paths and lets later drives change it. D1 guarantees the drive's launcher has `start`.

The job follows the unit and succeeds once the installer has taken the app over (the stopped marker is gone with the session's hold in place). It fails with the launcher's last log line when the unit ends first. From then on the install publishes its progress as every install does (`progress.py`), so VO UI follows it. The VO screen is stopped by then, and it shows the job's failure when it starts again.

**Alternative considered.** vo-status could do the staging in Rust. That was rejected because the bundle checks, the unpack rules, and the hand-off status are Python and shell today, and a second implementation would drift.

### D4. The session knows it wasn't started by QIDI's app
`usb_install` reads `result=untouched` from the hand-off status. It then skips `_restore_update_folder` and `_restore_missing_update_folder` beyond their existing "nothing missing" checks, since QIDI's folder was never emptied. It names the printer from the status as today. Its texts that say "QIDI's app" for where the touchscreen returns say "the touchscreen app you chose", which is already true on both paths.

To check while building: on the target firmware, `restore_soc_package_from_drive` must be a no-op when the system package file is already in place.

### D5. The VO screen's part
Settings → Updates gets a USB row, hidden unless the status reports a Valve Oil image for this printer on the drive. The row shows the drive's release with "newer", "same", or "older" against the installed one. It also shows **Install from USB drive** (hidden, not disabled, when D1 or D2 refuses, with the reason shown instead), a confirmation sheet ("The VO screen closes and the USB installer opens. Nothing changes until you tap Install."), and a "Starting the USB installer…" state while the job runs. Refusals use the existing blocker list. A mockup in VO UI's dark theme is approved before it's built, per the VO screen rules.

## Risks / Trade-offs

- **Anyone authorized on the LAN can start it.** The route uses vo-status's normal authorization, as Update now, Uninstall, and the SSH console do. The drive is world-writable through Moonraker's file manager, so a LAN client could place a bundle and start it. That client can already run root work through those actions, so nothing new is exposed. The session still waits for a tap on Install at the touchscreen before changing anything.
- **`~/valve-oil` is replaced before the operator confirms.** That is the same as the Offline Update path, and the installed state is unchanged until Install. If the operator quits, the next automatic update or Update now runs the drive's runtime against the older installed state, as after `install-latest.sh` without an install. That case is unchanged and out of scope.
- **Bundle hashing on a busy board.** This is limited by D2 to idle printers, once per drive, at low priority.
- **The VO screen stops before the installer draws.** `starting.png` covers the gap. When it can't be drawn, `launch.sh` starts the chosen app again (existing behavior).
- **Drive pulled mid-start.** `usb-start` and `launch.sh` fail on the missing files, the chosen app starts, and the job reports the failure.

## Migration Plan

None for installed printers. The first release with this change is the oldest drive the VO screen accepts (D1). Drives made earlier still work through QIDI's app.
