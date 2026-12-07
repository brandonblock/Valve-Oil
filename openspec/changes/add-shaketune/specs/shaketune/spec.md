# Spec Delta

## ADDED Requirements

### Requirement: Shake&Tune's tools run in Valve Oil
Valve Oil SHALL provide Shake&Tune's five tools on both Klippers under their upstream command names and parameters: input shaper per axis, belt comparison, vibrations profile, accelerometer axes map, and holding one excitation frequency. A tool SHALL refuse to start, before any motion, when the printer lacks what it needs: a `[resonance_tester]` section, an accelerometer for the measured axes, X/Y/Z homed, or the kinematics the tool supports. A tool SHALL never set the toolhead's acceleration to zero. Whether a test ends normally, fails or is cancelled, the acceleration, minimum cruise ratio, square corner velocity and input shaping SHALL be back to what they were before it started.

#### Scenario: A tool runs and reports
- **WHEN** the operator runs one of the tools from the console, a macro or Valve Oil UI on a homed printer
- **THEN** the toolhead makes the tool's moves while the accelerometer records
- **AND** the console reports the result once the analysis finishes: the recommended shapers and damping ratio, the belts' similarity and mechanical health, the vibrations' best speeds, the axes map, or the end of the excitation
- **AND** the result is saved for Valve Oil UI

#### Scenario: A tool can't run
- **WHEN** a requirement for the tool is missing, or a parameter is outside its range
- **THEN** the command fails with a message naming what is missing, and the toolhead doesn't move

#### Scenario: A test is interrupted
- **WHEN** a measurement fails or Klipper reports an error partway through
- **THEN** acceleration, minimum cruise ratio, square corner velocity and input shaping are restored, the accelerometer stops recording, and no partial result is saved

### Requirement: Measurement and analysis don't burden Klipper
While a tool records, Klipper's process SHALL hold no accelerometer sample beyond the batch it is writing. The analysis SHALL run in a separate low-priority process that loads nothing into Klipper. Klipper SHALL keep serving other requests while it waits for the analysis. The analysis SHALL stop after the configured timeout, and the command then fails with that reason.

#### Scenario: A long recording
- **WHEN** a test records for minutes, as a vibrations profile or a belt comparison does
- **THEN** Klipper's memory doesn't grow with the samples recorded, and its host timing is unaffected by the recording

#### Scenario: The analysis fails or times out
- **WHEN** the analysis exits with an error or exceeds the timeout
- **THEN** the command fails with the analysis's message, the moves' settings are already restored, and the raw recording is deleted unless the operator asked to keep raw data

### Requirement: Shake&Tune results
Each tool run SHALL save one result per measured axis or test in `config/vo_shaketune/<tool>/`. The result holds the test's parameters and everything Valve Oil UI draws, and its time and tool are in its file name. Valve Oil SHALL keep the newest `number_of_results_to_keep` results per tool and delete older ones. The analysis SHALL reproduce upstream Shake&Tune's numbers for the same recording, except where a fix listed in this change's design corrects upstream. Damping ratios SHALL come from the half-power points of the power spectrum.

#### Scenario: Results accumulate
- **WHEN** a tool has saved more results than `number_of_results_to_keep`
- **THEN** the oldest of that tool's results are deleted, and other tools' results are untouched

### Requirement: Shake&Tune in Valve Oil UI
Tune → Calibrate SHALL show a Shake&Tune card on printers with a `[resonance_tester]` section. The card SHALL:
- start each tool with its main options after a confirmation that names the moves it makes
- show progress while a tool runs
- list past results per tool, newest first, and allow deleting or downloading each one
- draw a chosen result as charts:
  - input shaper: the power spectrum per axis with each shaper's response, the peaks, the damping ratio, and the recommended shapers
  - belt comparison: both belts' spectra with paired peaks, the similarity and the mechanical health
  - vibrations profile: energy by speed and by angle, and the motor resonance
  - axes map: the detected `axes_map` with each axis's error
  - excitation: the spectrogram
- for an input shaper result, offer to apply the recommended shaper. This sets it for the session, and the existing pending-save notice saves it to `printer.cfg`.

Starting a tool SHALL be disabled while the printer prints or is busy.

#### Scenario: Operator runs a belt comparison from the card
- **WHEN** the operator starts a belt comparison and confirms
- **THEN** the command runs, the card shows that it is running, and when it ends the new result opens with its charts

#### Scenario: Applying a recommended shaper
- **WHEN** the operator applies a result's recommended shaper
- **THEN** Klipper uses that shaper type and frequency for the axis at once
- **AND** the pending-save notice offers to save it to `printer.cfg`
