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
Each tool run SHALL save one result per measured axis or test in `config/vo_shaketune/<tool>/`, holding the test's parameters and everything Valve Oil UI draws. The analysis SHALL reproduce upstream Shake&Tune's numbers for the same recording, except where `docs/tools.md` lists a correction. Damping ratios SHALL come from the half-power points of the power spectrum. A result SHALL report a case it can't decide in words, never as an error or a guess.

#### Scenario: Results accumulate
- **WHEN** a tool has saved more results than `number_of_results_to_keep`
- **THEN** the oldest of that tool's results are deleted, and other tools' results are untouched

#### Scenario: One belt much stronger than the other
- **WHEN** a belt comparison finds one belt at least 25% stronger than the other across 30 Hz or more of the swept range
- **THEN** the mechanical health is lowered, and the result names the stronger belt, the ratio and the range

#### Scenario: Best shaper at the top of the range
- **WHEN** the recommended shaper's frequency is the highest the search tried
- **THEN** the result warns that the resonance may be higher, and the search covered the whole tested range, above 150 Hz if tested

#### Scenario: Axes map can't decide
- **WHEN** two measured directions match the same chip axis, or every move looks like noise
- **THEN** the result says it can't determine the map, or that no motion was seen, and suggests no `axes_map`

#### Scenario: Vibrations profile has no good range
- **WHEN** a vibrations profile finds no speed range to recommend
- **THEN** the result says so, and still shows the measured energy

### Requirement: Shake&Tune in Valve Oil UI
Tune → Motion SHALL show Shake&Tune's tools on printers with a `[resonance_tester]` section. Each tool's row SHALL show its last result. Selecting a tool SHALL show its options, its saved values and its past results newest first, with open, download and delete. Running SHALL need a confirmation naming the moves. Starting SHALL be disabled while the printer prints or is busy. The tool that runs SHALL show its progress over the live accelerometer view.

#### Scenario: Operator runs a belt comparison from the card
- **WHEN** the operator starts a belt comparison from Motion and confirms
- **THEN** the command runs, Motion shows that it is running, and when it ends the new result opens under the panel with its charts

#### Scenario: A sweep draws as it runs
- **WHEN** the input shaper or belt comparison sweeps
- **THEN** the live spectrum shows the frequency being swept and the response measured so far, and the waterfall shows the sweep

#### Scenario: A stepped test shows its step
- **WHEN** a vibrations profile or axes map runs
- **THEN** Motion shows which speed and angle, or which move, is being measured, and how many remain

#### Scenario: Opening a result
- **WHEN** the operator opens a result
- **THEN** Motion draws the tool's charts under the panel:
  - input shaper: the spectra with each shaper's response, the peaks, the damping ratio and the recommended shapers
  - belts: both belts' spectra with paired peaks, the similarity and the mechanical health
  - vibrations: energy by speed and angle, and the motor resonance
  - axes map: the detected `axes_map` with each axis's error
  - excitation: the spectrogram
- **AND** any warning the analysis gave is shown with the result

#### Scenario: Applying a recommended shaper
- **WHEN** the operator applies an input shaper result's recommended shaper
- **THEN** Klipper uses that shaper type and frequency for the axis at once
- **AND** the pending-save notice offers to save it to `printer.cfg`
