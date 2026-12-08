## 1. Check QIDI's drying on each firmware

- [ ] 1.1 Find the command and arguments QIDI's touchscreen app sends for Dry and Stop on Max 4, Plus 5, and Smart 5, and record them in the QIDI Box observations.
- [ ] 1.2 Find the arguments of `ENABLE_BOX_DRY` and `DISABLE_BOX_DRY` on each firmware that has them, and the target `box_extras` sets for each drying start.
- [ ] 1.3 Find whether `box_extras` restarts drying from the saved `box_drying_state` when Klipper starts, and how `vo_box_heat` stops that before any turn.
- [ ] 1.4 Find whether QIDI's Box code turns a Box heater off after a time (the controller's Box heater-timeout warning), and settle how a long timed heat survives it.

## 2. Klipper and installer

- [ ] 2.1 Add `installer/klipper/extras/box_heat.py` (`vo_box_heat`) and its cfg. It takes over the drying start and stop commands, sets and ends the Box heater target, keeps one end time per Box, ends the timer when the target goes to 0 from any writer, and publishes end times in its status.
- [ ] 2.2 Remove `box_dry_guard.py` and `box_dry_guard.cfg`. Swap the installer operations in `installer/package.yaml`, make upgrades from every earlier version remove the guard, and update `installer/supported_upgrade_sources.yaml` if a guarded target changes.
- [ ] 2.3 Keep `print_guard`'s installer lock on the drying start commands, and test the order the two modules wrap them in.
- [ ] 2.4 Make `box_spool_roll` turn whenever a Box heats. Drop `vo_box_spool_roll`, the QIDI-drying exception, and `enabled` from its status.
- [ ] 2.5 Add tests for the timed heat, the timer and target interplay, restart, the lock, and the spool rule without the switch. Add G-code flow coverage for a print starting during a timed heat and a timed heat starting during a print, with the `box_extras` stand-in in `installer/tests/gcode_flow/qidi.py`.

## 3. VO UI

- [ ] 3.1 Rework `HeaterDialog` into one Heat form with "Turn off after", the running view with time left from `vo_box_heat`, and changing or clearing the time while heating.
- [ ] 3.2 Remove `box-dry.ts` and its `box_dry` record, `dryBlocker`, `canDry`, `dryRolls`, Dry-only strings, and the spool switch in Box settings. Update en/es/ru, the fake Moonraker, and tests.

## 4. VO screen

- [ ] 4.1 Rework `screens/qbox/heater.rs` and the Box data to match the VO UI, reading time left from `vo_box_heat`, and update fixtures and tests.

## 5. Fluidd fork

- [ ] 5.1 Remove the spool switch from the fork's Box settings and show time left beside the Box heater on the Box card. Release it and pin it in `installer/package.yaml`.

## 6. Docs and release

- [ ] 6.1 Update `docs/qidi-box.md` and the QIDI Box observations for timed heat, spool turning, and QIDI's screen.
- [ ] 6.2 Bump the version and add a `CHANGELOG.md` section for operators.
- [ ] 6.3 Run `python3 scripts/check_changed.py`.

## 7. Printer check

- [ ] 7.1 On one printer, the operator starts a print while a Box heats on a timer with spools in empty slots. The print runs normally, the spools turn, and the heater goes off when the time runs out.
