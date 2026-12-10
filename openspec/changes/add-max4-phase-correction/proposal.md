# Proposal

## Why

Phase correction refuses on the Max 4 because its closed-loop X/Y drivers have no microstep counter. Hardware tests on 2026-12-08/09 found a read-only way to get the drivers' coil angle at standstill. The motors' second and fourth harmonics stayed put across Klipper restarts, driver reboots and power cycles, warm and cold, so a correction of those two holds with no step per print or per power-on.

## What Changes

- Phase correction becomes available on the Max 4's closed-loop drivers (QIDI firmware `03.01.10.15`, work mode 1, step filter 1500 Hz), under Valve Oil's Klipper. Other closed-loop setups still refuse with the reason.
- **Angle.** The angle is read from each driver at standstill with its raw encoder and position error, after each home, motor enable, Klipper start and position-error reset, as the microstep counter is on the Plus 5.
- **Harmonics.** The Max 4 calibrates, verifies and corrects the second and fourth harmonics only. The first changes with each driver boot and drifts as the printer warms after a cold start, so a saved correction can't follow it.
- **Driver setup.** The setup the correction checks on the Max 4 is the closed-loop driver's (firmware, work mode, step filter, run current, microsteps), not a Trinamic chopper.
- **Max 4 area.** The Max 4 gets a calibration centre and area in front of its rear windows.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `phase-correction`:
  - Availability extends to the Max 4's closed-loop drivers.
  - The angle source and setup check cover those drivers.
  - Closed-loop drivers are corrected at their second and fourth harmonics.

## Impact

- `installer/klipper/extras/phase_correction.py`: a closed-loop angle source, its driver check and fingerprint, and when it reads.
- `installer/klipper/extras/step_loss_monitor.py`: an event after `RESET_MOTOR_POSITION_ERROR`, which re-seeds the drivers' angle.
- `installer/klipper/printers/max4/printer_profile.cfg`: harmonics, calibration centre and area.
- Tests in `installer/tests/klipper/`.
- `docs/tools.md`, `CHANGELOG.md`, and `openspec/observations/qidi-platform.md` (the angle read and the boot- and temperature-dependent first harmonic, which replace its "Unresolved" note).
- Closed-loop safety: each encoder read sets `closed_loop`'s `coder_zero` first.
