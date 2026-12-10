# Tasks

## 1. Closed-loop angle source (Klipper module)

- [x] 1.1 Add `ClosedLoopAngle` to `installer/klipper/extras/phase_correction.py`.
  - It reads `31 00`/`39` pairs with `coder_zero` set before each encoder read, and computes theta = (err − 3.125·enc) mod 1024.
  - It accepts a pair only within 1.5 counts of a multiple of 8, takes the value two pairs agree on, and gives direction +1 and 128 phases.
  - Verify with fake-driver tests in `installer/tests/klipper/test_phase_correction.py`: agreeing reads, an encoder flicker, an off-grid theta, no reply, and an unsettable `coder_zero`.
- [x] 1.2 Choose the source in `_find_hardware`.
  - Trinamic first, then a closed-loop driver mapped by `cl_interface`, then the firmware/mode/filter check (`0x40` `03.01.10.15`, `00 82` = 1, `00 87` = 0).
  - Each refusal names its reason.
  - Verify with tests for the Max 4 accepted, a wrong firmware/mode/filter refused with the reason, and the Plus 5 path unchanged.
- [x] 1.3 Add the closed-loop fingerprint and its setup comparison.
  - The fingerprint holds firmware, work mode, step filter, and run current and microsteps from the `0x47` settings dump, plus step distance, direction and phases.
  - Verify with a test that a changed run current switches the motor off with "setup changed".
- [x] 1.4 Set when closed-loop reads happen.
  - Read after a home, enable, Klipper start, ENABLE and `RESET_MOTOR_POSITION_ERROR` (an event from `step_loss_monitor`).
  - Don't poll at idle.
  - Verify with a test that a disable/enable re-reads, and with a test that no idle reads go on the bus.

## 2. Max 4 profile

- [x] 2.1 Set the Max 4's `[vo_phase_correction]` in `installer/klipper/printers/max4/printer_profile.cfg`.
  - `harmonics: 2, 4`, `calibration_center: 195, 195` and `calibration_area: 60, 40, 330, 370`, replacing the "refuses" comment.
  - A calibration's first travel moves straight forward into the area from behind it.
  - Verify with `installer/tests/printer_geometry.py` REAR_LIMITS checks, the Klipper config tests, and a test that a Max 4 calibration's setup has harmonics [2, 4].

## 3. Docs and records

- [x] 3.1 Update the operator docs.
  - `docs/tools.md` (the Max 4, its H2/H4 correction and what to expect) and the `CHANGELOG.md` entry.
  - Verify with the docs and changelog checks.
- [x] 3.2 Update the Max 4 closed-loop section in `openspec/observations/qidi-platform.md`.
  - The theta read and its sign, re-seeds, the `0x47` run current and microsteps, the per-boot H1 and its drift after a cold start, the motors-on `0xEA` DC shift, and `0x41` reboot ordering, with qualifiers.
  - Replace the "Unresolved" anchor note and the "isn't readable" line.
  - Verify with the openspec check.

## 4. Checks

- [x] 4.1 Run `python3 scripts/check_changed.py` and fix what it reports. Verify that it passes.

## 5. Hardware (Max 4, with the user's OK for motion and power cycles)

- [x] 5.1 Install the branch with `scripts/build_copy_dry_run.sh --host 192.168.1.166 --install`. Verify that `VO_PHASE_CORRECTION_STATUS` shows both motors available.
- [x] 5.2 Calibrate, then verify after a Klipper restart and after a cold power cycle (printer off at least 30 minutes).
  - Expect H2 and H4 corrected at every speed where they're above the noise, in both verifies.
  - Verify with the calibration and verify reports.
  - Recorded 2026-12-09: calibration took 11.5 min. H2/H4 verified at −90 % X and −82 % Y after a Klipper restart, and −89 % and −84 % after a cold power cycle (off about 70 minutes).
- [x] 5.3 Check that the Plus 5 is unchanged. Verify with the Plus 5 tests in `installer/tests/klipper/test_phase_correction.py`, which pass unchanged. The user chose not to re-run the Plus 5 on hardware.
