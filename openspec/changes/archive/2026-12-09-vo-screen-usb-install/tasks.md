# Tasks

## 1. Launcher and session

- [x] 1.1 `installer/usb/launch.sh start <printer_data> <drive> <sha256>`: `launch` without waiting for QIDI's app to restart and without purging the hand-off package. It stops whichever app runs for the starting screen. Verify with new cases in `installer/tests/lifecycle/test_usb_handoff.py` for start, starting-screen failure, a bad pin, and cleanup starting the chosen app.
- [x] 1.2 `usb_install`: with hand-off status `result=untouched`, skip the update-folder restores. Make "QIDI's app" texts about where the touchscreen returns say the chosen app. Confirm `restore_soc_package_from_drive` is a no-op when the package file is in place. Verify with tests for an untouched start on supported and target firmware and for quit, and with the existing USB session tests still passing.
- [x] 1.3 `installer/runtime/usb_start.py` and `bootstrap.py usb-start --drive --zip`. It checks the printer, D1 (drive ≥ installed), and D2 (the zip whose pin matches the bundle), copies and checks the bundle, stages the zip's launcher files, writes the hand-off status, and starts `launch.sh start` in a transient unit. It waits until the session holds the touchscreen or the unit ends. Verify with lifecycle tests for each refusal, stale zips beside a newer bundle, a drive pulled mid-copy, and the unit ending early.

## 2. Status service

- [x] 2.1 `api/status` reports the drive's Valve Oil image for this printer: the release, newer/same/older, the mixed-releases case, and present-without-release while busy. The bundle hash is cached per drive and computed only while idle, at low priority. Verify with interface tests in `installer/tests/interface/` using a temporary drive folder and stale zips.
- [x] 2.2 `POST api/usb-install` and job kind `usb_install`, run as root. It gives Update now's refusals plus D1 and D2, is followed through the job record, and reports success once the installer holds the touchscreen or failure with the launcher's last log line. Verify with interface tests using the `bootstrap` fake held and failing. Rebuild `vo-services` with `scripts/build_vo_services.py --install`.

## 3. VO screen

- [x] 3.1 Mockup of the Settings → Updates USB row (newer, same, older, mixed, busy), the confirmation sheet, and the starting state, on `ui/dev/vo-screen/`, for the user's approval on each printer's glass.
- [x] 3.2 Build the approved row, sheet, and starting state from the status and job, with the offer hidden when refused and the reasons shown. Verify with fixtures for each state and `scripts/check_vo_services.py`.

## 4. Docs

- [x] 4.1 `docs/install.md` "Install from a USB drive" and `docs/vo-screen.md` "Installing from a USB drive" describe starting from Settings → Updates, the newer-or-same rule, and that QIDI's own packages still need QIDI's app. Update `docs/under-the-hood.md`'s USB installer section and `CHANGELOG.md`.

## 5. Checks

- [x] 5.1 `python3 scripts/check_changed.py` passes.
