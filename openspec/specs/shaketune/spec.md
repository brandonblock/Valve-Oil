# shaketune Specification

## Purpose

Shake&Tune's measurement tools run in Valve Oil on QIDI's Klipper and Valve Oil's. A Klipper module records the accelerometer to a file, `vo-services` analyzes it outside Klipper, and Valve Oil UI runs the tools and draws their results.

## Requirements

### Requirement: Shake&Tune's tools run in Valve Oil
Valve Oil SHALL provide Shake&Tune's five tools on both Klippers under their upstream command names and parameters: input shaper per axis, belt comparison, vibrations profile, accelerometer axes map, and holding one excitation frequency. A tool SHALL refuse to start, before any motion, when the printer lacks what it needs. A tool SHALL never set the toolhead's acceleration to zero.

#### Scenario: A tool runs and reports
- **WHEN** the operator runs one of the tools from the console, a macro or Valve Oil UI on a homed printer
- **THEN** the toolhead makes the tool's moves while the accelerometer records
- **AND** once the analysis finishes, the console reports the result: the recommended shapers and damping ratio, the belts' similarity and mechanical health, the vibrations' best speeds, the axes map, or the end of the excitation
- **AND** the result is saved for Valve Oil UI

#### Scenario: A tool can't run
- **WHEN** a `[resonance_tester]` section, an accelerometer for the measured axes, homed axes, or supported kinematics are missing, or a parameter is outside its range
- **THEN** the command fails with a message naming what is missing, and the toolhead doesn't move

#### Scenario: A test ends or is interrupted
- **WHEN** a test ends normally, or a measurement fails or Klipper reports an error partway through
- **THEN** acceleration, minimum cruise ratio, square corner velocity and input shaping are back to what they were before it started, and the accelerometer has stopped recording
- **AND** a failed test saves no partial result

### Requirement: Measurement and analysis don't burden Klipper
While a tool records, Klipper's process SHALL hold no accelerometer sample beyond the batch it is writing. The analysis SHALL run in a separate low-priority process that loads nothing into Klipper. Klipper SHALL keep serving other requests while it waits, up to the configured timeout.

#### Scenario: A long recording
- **WHEN** a test records for minutes, as a vibrations profile or a belt comparison does
- **THEN** Klipper's memory doesn't grow with the samples recorded

#### Scenario: The analysis fails or times out
- **WHEN** the analysis exits with an error or exceeds the timeout
- **THEN** the command fails with the analysis's message, or with the timeout, and the raw recording is deleted unless the operator asked to keep raw data

### Requirement: Shake&Tune results
Each tool run SHALL save one result per measured axis or test in `config/vo_shaketune/<tool>/`, holding the test's parameters and everything Valve Oil UI draws. The analysis SHALL reproduce upstream Shake&Tune's numbers for the same recording, except where a fix listed in this change's design corrects upstream. Damping ratios SHALL come from the half-power points of the power spectrum.

#### Scenario: Results accumulate
- **WHEN** a tool has saved more results than `number_of_results_to_keep`
- **THEN** the oldest of that tool's results are deleted, and other tools' results are untouched

### Requirement: Shake&Tune in Valve Oil UI
Tune → Calibrate SHALL show a Shake&Tune card on printers with a `[resonance_tester]` section. It starts each tool after a confirmation naming the moves, shows progress, and lists each tool's past results newest first, with open, download and delete. Starting a tool SHALL be disabled while the printer prints or is busy.

#### Scenario: Operator runs a belt comparison from the card
- **WHEN** the operator starts a belt comparison and confirms
- **THEN** the command runs, the card shows that it is running, and when it ends the new result opens with its charts

#### Scenario: Opening a result
- **WHEN** the operator opens a result
- **THEN** the card draws the tool's charts:
  - input shaper: the spectra with each shaper's response, the peaks, the damping ratio and the recommended shapers
  - belts: both belts' spectra with paired peaks, the similarity and the mechanical health
  - vibrations: energy by speed and angle, and the motor resonance
  - axes map: the detected `axes_map` with each axis's error
  - excitation: the spectrogram

#### Scenario: Applying a recommended shaper
- **WHEN** the operator applies an input shaper result's recommended shaper
- **THEN** Klipper uses that shaper type and frequency for the axis at once
- **AND** the pending-save notice offers to save it to `printer.cfg`
