# valve-oil-calibration-controls Specification

## Purpose

Let operators understand calibration state and options without confusing homed coordinates with readiness, or display settings with physical printer actions.

## Requirements

### Requirement: Homing status does not claim printer readiness

Tune's header SHALL show, on every tab, whether coordinates are homed without claiming that the printer is ready for calibration. It SHALL retain the homing prerequisite hint when axes are not fully homed and keep homing disabled while the printer is busy.

#### Scenario: Homed printer is printing or paused

- **WHEN** all axes are homed and a print is running or paused
- **THEN** the header shows the homed status without a readiness message
- **AND** the homing action is disabled

#### Scenario: Idle printer with or without homed coordinates

- **WHEN** an idle printer's axes change from not fully homed to fully homed
- **THEN** the prerequisite hint is shown only before all axes are homed
- **AND** the existing homing action remains available without a generic readiness message

### Requirement: Russian calibration labels describe their effects

Russian labels SHALL describe the bed-soak option as completing the test when bed geometry stabilizes and the wireframe option as showing mesh lines. Relabeling SHALL preserve their settings, commands, and existing behavior.

#### Scenario: Operator reads bed-soak and mesh controls

- **WHEN** the operator opens bed-soak setup or the 3D bed mesh in Russian
- **THEN** the controls read "Завершить тест, когда геометрия стола стабилизируется" and "Показать линии сетки", respectively
- **AND** each complete label remains visible within its control area

### Requirement: Pending configuration notice separates heading and action

The pending-save notice SHALL give its heading a full-width row above the change description and save action. Its Russian heading SHALL read "Несохранённые изменения". Its description SHALL name what is not yet saved to printer.cfg, or, with nothing listed, say that the last save couldn't be confirmed. All content SHALL remain contained at narrow widths, preserving pending-item filtering, save confirmation and print-state safeguards.

#### Scenario: Pending changes during printing or pause

- **WHEN** pending configuration changes are shown while a print is running or paused
- **THEN** the heading occupies its own full-width row
- **AND** the description and disabled save button appear below without overlapping the heading or exceeding the notice

#### Scenario: Operator requests saving while idle

- **WHEN** the printer is idle and the operator activates the notice's save button
- **THEN** the existing confirmation explains the configuration write and restart
- **AND** dismissing it sends no save command

### Requirement: Tune groups calibrations by what they measure
Tune SHALL show three tabs. Bed holds the bed mesh, bed soak, Z tilt and bed screws. Probe holds probe accuracy, the load-cell check and endstops, and charts each probe accuracy sample against the samples' median. Tune SHALL NOT offer the probe's Z offset calibration. Motion holds the accelerometer's tools. A tab or tool SHALL show only when the printer has what it needs. Old links to Tune's Calibrate tab SHALL open Probe, and old links to the bed soak tab SHALL open Bed.

#### Scenario: Operator opens Tune
- **WHEN** the operator opens Tune on a printer with a probe, a bed mesh and a `[resonance_tester]` section
- **THEN** Tune shows Bed, Probe and Motion, and each calibration appears on exactly one of them

#### Scenario: Probe accuracy result
- **WHEN** a probe accuracy run has finished and the console still holds every one of its samples
- **THEN** Probe charts each of the run's samples in order with its range, and shows the run's range, deviation, average, median, lowest and highest

#### Scenario: Printer without an accelerometer test
- **WHEN** the printer has no `[resonance_tester]` section
- **THEN** Tune shows no Motion tab

### Requirement: Motion stays dark
Motion's panel SHALL use the dark theme whichever theme the operator chose, and SHALL fit narrow screens by stacking its tool list, scope and controls.

#### Scenario: Light theme
- **WHEN** the operator uses the light theme and opens Motion
- **THEN** Motion's panel is dark, and the rest of the page and the results under it follow the light theme

### Requirement: Tune shows the camera and explains each calibration
Tune SHALL use the page's full width. Each tab SHALL show the printer's camera beside its calibrations, the camera Home shows first or else the first camera, and none on a printer without one. Each calibration SHALL have a help button beside its title that opens what it does and how to use what it finds, and shows nothing until opened.

#### Scenario: Watching a calibration run
- **WHEN** the operator runs a calibration from Bed, Probe or Motion on a printer with a camera
- **THEN** the camera shows beside the calibration's controls while it runs

#### Scenario: Opening help
- **WHEN** the operator opens a calibration's help on any screen width
- **THEN** a panel says what the calibration does and how to use its result, fits on the screen, and closes on a click elsewhere, Escape, or scrolling
