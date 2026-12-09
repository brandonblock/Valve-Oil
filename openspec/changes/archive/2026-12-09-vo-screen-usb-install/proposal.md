# Proposal

## Why

Valve Oil's USB installer starts only from QIDI's app's **Firmware → Offline Update**. With the VO screen on the touchscreen, QIDI's app isn't running, so an operator with a drive at the printer has to switch apps first (`docs/vo-screen.md`, "Installing from a USB drive"). A new install puts the VO screen on every printer, so most printers now need that detour to update from a drive, and many operators won't know about it.

## What Changes

- The VO screen offers **Install from USB drive** in **Settings → Updates** while the mounted drive holds a Valve Oil USB image for the printer. It shows the drive's release beside the installed one and starts the same USB installer QIDI's Offline Update starts, with the same screens, questions, safeguards, firmware update, log on the drive, and restart.
- A new status-service action starts it, with refusals given before anything stops: a print running, paused, or starting, a heater target, an install, update, check, or QIDI firmware update in progress, a recovery record, or a drive release older than the installed one.
- Started from the VO screen, the installer runs the drive's release without QIDI's app, dpkg, or the hand-off package. QIDI's update folder is never emptied, so it needs no restoring.
- A USB session started either way ends on the app the operator chose, not always on QIDI's app.
- VO UI doesn't offer it, since the USB installer's questions are on the touchscreen (user decision, 2026-12-09). A raw QIDI SOC package on a drive still needs QIDI's app. The VO screen's **Settings → Screen** switch reaches it at the printer.
- Docs: `docs/install.md` and `docs/vo-screen.md` drop "switch to QIDI's app first" for Valve Oil's drive.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: the USB installer can also be started from the VO screen, ends on the chosen app, and leaves QIDI's update folder untouched when started that way.
- `valve-oil-screen`: Settings → Updates offers the drive's release. The status-service requirement allows this one action, which VO UI doesn't offer.

## Impact

- `rust/vo-services/src/status/`: the drive's Valve Oil image in `api/status`, and a new job kind and route that starts the USB installer as root, like Uninstall.
- `installer/runtime/`: a new entry (`bootstrap.py usb-start`) that checks the drive's zip and bundle pin, unpacks the bundle as `installer/usb/launch.sh` does, stops the VO screen, and runs the drive's `bootstrap.py usb --drive`. `usb_install.py` learns where it was started, so its texts and its update-folder steps fit.
- `rust/crates/vo-screen/`: the Settings → Updates row and its confirm and progress states. Needs a mockup approved first, as every VO screen screen does.
- `installer/usb/launch.sh` and `postinst`: unchanged, apart from shared code moved into the runtime if it fits.
- Tests: interface tests for the new route, lifecycle tests for the start path, VO screen fixtures. Docs and CHANGELOG.
