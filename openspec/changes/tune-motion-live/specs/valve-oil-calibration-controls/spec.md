# Spec Delta

## ADDED Requirements

### Requirement: Tune groups calibrations by what they measure
Tune SHALL show three tabs. Bed holds the bed mesh, bed soak, Z tilt and bed screws. Probe holds probe accuracy, Z offset, the load-cell check and endstops. Motion holds the accelerometer's tools. A tab or tool SHALL show only when the printer has what it needs. Old links to Tune's Calibrate tab SHALL open Probe, and old links to the bed soak tab SHALL open Bed.

#### Scenario: Operator opens Tune
- **WHEN** the operator opens Tune on a printer with a probe, a bed mesh and a `[resonance_tester]` section
- **THEN** Tune shows Bed, Probe and Motion, and each calibration appears on exactly one of them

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

## MODIFIED Requirements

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
