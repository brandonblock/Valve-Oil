# Proposal

## Why

QIDI's firmware package deletes every regular file in `printer_data/config` except six names, then installs its stock config. A Valve Oil firmware update puts back only the `SAVE_CONFIG` block and `saved_variables.cfg`, so anything else the operator changed is gone afterwards. Issue #380's reporter lost `[shaketune]`, `[skew_correction]`, `max_velocity` and their input shaper damping ratios at the 07.02 update, and restores them by hand after each update. The next QIDI firmware a release delivers would do the same to every operator.

## What Changes

- The update carries from the config backup it already takes before QIDI's package runs, which since #531 holds links and without which the package isn't installed. It takes the regular files the package's `preinst` deletes. The backup is taken once per update, so a resumed update never carries QIDI's files.
- After the package installs, before the existing calibration restore, it compares each file with QIDI's stock config for the firmware being replaced. That stock config ships in the bundle under `installer/stock/`. From the comparison it puts back what the operator changed:
  - The operator's own files, ones that QIDI's stock config doesn't have, come back as they were. Examples are their macros, a `shaketune.cfg`, and Shake&Tune's results.
  - In `printer.cfg`, `moonraker.conf` and QIDI's other Klipper and Moonraker config files, sections the operator added come back whole. So do options they added or changed, even where QIDI's new firmware ships a different default. The SAVE_CONFIG restore that follows then also keeps saved profiles of sections that are now present again, such as `skew_correction <name>`.
  - A value Valve Oil itself set, a line Valve Oil added, or a section Valve Oil deleted is never carried as the operator's. The install that follows the update sets Valve Oil's values for the new firmware as before, and leaves the operator's changed values alone, as it does now.
- Some changes aren't carried. These are sections or options the operator removed from QIDI's stock config, changes to a section QIDI's new firmware no longer has, edited QIDI files that aren't Klipper or Moonraker config, and every change when no stock config exists for the old firmware. The update result names each one with the config backup's path, as it does for calibration it can't carry.
- The update result lists what was carried back.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-firmware-updates`: a new requirement that a firmware update keeps the operator's config changes, beside the existing saved calibration restore. The calibration restore runs after the carry and sees the sections it brought back, so its existing rule keeps their saved profiles with no change to its own wording.

## Impact

- `installer/runtime/firmware_update.py` (`_restore_calibration` runs the carry first and puts its summary first). A new module, `installer/runtime/config_carry.py`, compares and merges Klipper/Moonraker config files with QIDI's stock config.
- Reads the bundled `installer/stock/qidi-<printer>-defaults/firmwares/<firmware>/config/` at update time. The old firmware's snapshot must therefore stay in the bundle for every firmware a release can update from. A check enforces that.
- `docs/` (what a firmware update keeps) and `CHANGELOG.md`.
- Not covered: a QIDI update the operator installs outside Valve Oil, from USB or the touchscreen. Valve Oil isn't running then.
