## MODIFIED Requirements

### Requirement: Guarded motion and calibration optimization
Valve Oil's configuration SHALL reduce homing, probing, mesh, and filament-transition overhead only where the selected firmware baseline, valid installer state, or explicit saved-mesh preference proves the change safe.

#### Scenario: Recognized state receives Valve Oil behavior
- **WHEN** supported stock or proven prior-managed motion and timing inputs are installed
- **THEN** guarded values and firmware-scoped payloads from `installer/package.yaml` are applied
- **AND** unrecognized live values are preserved as user-modified
- **AND** production payloads remain syntax-valid and exclude diagnostic-only commands

#### Scenario: Closed-loop homing safety remains intact
- **WHEN** X or Y homes
- **THEN** QIDI controller ordering, two-strike validation, retry/error handling, synchronization behavior for the selected firmware, and final backoff remain active
- **AND** reduced waits and speeds do not add firmware behavior absent from that baseline

#### Scenario: Homing and print preparation avoid redundant motion
- **WHEN** full, per-axis, or lazy homing and print preparation run
- **THEN** normal homing performs the requested axes, lazy homing skips requested axes already known, and Z homes required unknown X/Y first
- **AND** temporary motion settings are restored
- **AND** Z tilt and the selected fresh adaptive or named saved-mesh preparation run without redundant homing or stale active mesh state
- **AND** after Z tilt adjust, Z homes again before the mesh is measured or loaded

#### Scenario: Unshaped axes use QIDI's default input shaper
- **WHEN** Klipper starts, or X/Y homing finishes, with `[input_shaper]` loaded and no live frequency on X or Y
- **THEN** each such axis gets QIDI's stock calibration, EI at 54.4 Hz on X and MZV at 36.2 Hz on Y, at runtime only, without writing `printer.cfg`
- **AND** after X/Y homing it is applied before the move to the Z homing point

#### Scenario: Homing limits acceleration until input shaper calibration is saved
- **WHEN** homing finishes and X or Y lacks a saved input shaper calibration, counting one waiting for `SAVE_CONFIG`, or has no live shaper frequency
- **THEN** acceleration is set to the lower of `[printer] max_accel` and QIDI's post-homing 10000 mm/s² instead of `max_accel`
- **AND** once both axes have a saved calibration and a live frequency, including after calibration without a restart, homing restores `max_accel`, even when a measured calibration equals QIDI's stock values

#### Scenario: Printer warnings are published as status
- **WHEN** X or Y lacks a saved input shaper calibration or a live shaper frequency
- **THEN** Klipper status `vo_printer_warnings.warnings` lists one `error` entry with an id, a title, and a message that names the acceleration limit, saying input shaping is off while an axis has no live frequency, and otherwise that QIDI's default shaper is in use
- **AND** the list is empty once both axes have a saved calibration and a live frequency
- **AND** the startup and homing console warnings print each listed entry, so the console and any status reader show the same text

#### Scenario: Runtime Z offset survives preparation
- **WHEN** start G-code captures the saved runtime Z offset
- **THEN** the offset is cleared before homing, tilt, and mesh preparation
- **AND** the captured value is reapplied after mesh preparation
- **AND** saved fallback is used only when the session has no capture

#### Scenario: Print ends before the offset is reapplied
- **WHEN** a print is cancelled or ends after start G-code clears the runtime Z offset but before the captured value is reapplied
- **THEN** end-of-print handling leaves the saved `z_offset` unchanged and reports that it was not saved
- **AND** a print that ends after reapplication saves the runtime offset, including touchscreen adjustments, as before

#### Scenario: The print file's own Z adjustments are not saved
- **WHEN** the print file, or a macro one of its lines calls, adjusts the runtime Z offset by `Z_ADJUST`, such as a filament profile's start G-code
- **THEN** the offset saved at the print's end, finished or cancelled, leaves those adjustments out, so a cancel that skips the profile's end G-code doesn't add them to the saved offset
- **AND** adjustments from the touchscreen, Valve Oil UI, Fluidd, or the console during the print are still saved
- **AND** an absolute Z offset set from anywhere replaces the earlier adjustments, so only the file's adjustments after it are left out

#### Scenario: A print with a measured Z offset ends
- **WHEN** a print that used a measured Z offset ends, finished or cancelled
- **THEN** the saved `z_offset` is unchanged, and only the operator's adjustment to the measured offset is saved, without the print file's own adjustments
- **AND** one resumed after a power cut or a Klipper restart saves nothing
