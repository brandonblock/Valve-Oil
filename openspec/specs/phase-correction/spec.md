# phase-correction Specification

## Purpose

Phase correction measures each X/Y motor's per-electrical-cycle ripple with the toolhead accelerometer and cancels it by shifting step timing on Valve Oil's Klipper. It covers the correction profile, the checks before the correction applies, and its card on Valve Oil UI's Tune → Motion.

## Requirements

### Requirement: Phase correction is available where it can work
Phase correction SHALL be available only under Valve Oil's Klipper, with a configured accelerometer, on printers whose X and Y motors have one of two kinds of driver:
- Trinamic drivers with a readable microstep counter.
- The Max 4's closed-loop drivers on a firmware, work mode and step filter whose angle read is known.

Elsewhere, its commands SHALL refuse without motion, and its status SHALL name the reason.

#### Scenario: Printer that can't use it
- **WHEN** the printer runs QIDI's Klipper, or its X or Y motor has neither kind of driver (Smart 5), or a Max 4 closed-loop driver reports another firmware, work mode or step filter
- **THEN** every phase correction command fails before any motion with a message naming the reason
- **AND** the status reports phase correction as unavailable with that reason

### Requirement: Calibration measures and stores a profile
`VO_PHASE_CORRECTION_CALIBRATE` SHALL measure each corrected motor at constant speeds across the calibrated range, one motor at a time, with the accelerometer. It SHALL then save a profile of correction tables with the driver setup it was measured with, keep the previous profile for restoring, and switch the correction on. A calibration that yields no usable table for a motor SHALL leave that motor's previous profile and on/off state unchanged.

#### Scenario: Calibration completes
- **WHEN** the operator calibrates a homed, idle printer
- **THEN** the toolhead runs single-motor strokes through the calibration centre inside the printer's calibration area
- **AND** the profile and a calibration report are saved, the previous profile is kept, and the correction is on for each motor with a usable table

#### Scenario: Calibration can't start
- **WHEN** a print is running or paused, the axes aren't homed, the accelerometer is missing, or a motor's electrical angle can't be read
- **THEN** the command fails with a message naming what is missing, and the toolhead doesn't move

#### Scenario: Calibration is stopped or fails
- **WHEN** the operator stops a calibration, or a measurement fails partway through
- **THEN** the toolhead stops after the current stroke, acceleration and input shaping are back to what they were, the previous profile stays in use, and no partial profile is saved

### Requirement: Calibration moves stay inside the printer's calibration area
Calibration and verification strokes, and the moves to and from them, SHALL stay inside the axis limits minus a margin and inside the printer's calibration area, which excludes regions where the printer's rear limits narrow X. A speed whose stroke doesn't fit SHALL be skipped and reported, not shortened past its minimum length.

#### Scenario: Stroke would leave the area
- **WHEN** a requested speed's stroke can't fit inside the calibration area around the calibration centre
- **THEN** that speed isn't measured, and the report names it as skipped for lack of room

### Requirement: Verification compares the correction off and on
`VO_PHASE_CORRECTION_VERIFY` SHALL measure each corrected motor at a set of speeds with the correction off and on in randomised pairs, and report each motor's change in motor-harmonic vibration and in all vibration above 20 Hz, per speed and over the range, with confidence intervals. Verification SHALL NOT change the profile or the on/off state.

#### Scenario: Verification completes
- **WHEN** the operator verifies a calibrated, homed, idle printer
- **THEN** a verification report is saved, and the console shows each motor's overall change with its confidence interval
- **AND** the correction's on/off state is what it was before

### Requirement: The correction applies only with a matching setup and a known angle
At startup and whenever the printer stands still, a motor SHALL be corrected only when its driver setup matches the profile's and its electrical angle is read from its driver at a standstill: the microstep counter on Trinamic drivers, the encoder and position error on closed-loop drivers. A mismatch SHALL switch that motor's correction off with a message, and a later match SHALL switch it back on. A driver resting between microsteps SHALL be corrected at its measured angle.

#### Scenario: Driver setup changed after calibration
- **WHEN** a motor's run current, microsteps, chopper, work mode or step filter differ from the profile's
- **THEN** that motor isn't corrected, the console and status say its setup changed since calibration, and recalibrating is suggested

#### Scenario: Homing lowers the motor current
- **WHEN** the printer's homing lowers the X/Y current or changes the drivers' chopper while it homes, and puts them back after
- **THEN** the correction doesn't switch off, and no setup change is reported
- **AND** a setup still changed once the printer is idle switches the correction off as above

#### Scenario: Driver rests between microsteps
- **WHEN** a driver's microstep counter rests between whole microsteps and Klipper's own phase tracking rounds it differently after a home
- **THEN** the motor stays corrected, using the angle its counter reports

#### Scenario: A home's read is a microstep off
- **WHEN** the counter read where an endstop stopped the motor is up to a microstep off the steps sent, and the first read after the motor moves again follows the steps
- **THEN** the motor stays corrected, at the angle from the read after the move
- **AND** if the printer homes and then probes before standing idle, that read is taken at a standstill before the probing move

#### Scenario: Closed-loop driver re-seeds its angle
- **WHEN** a closed-loop motor is disabled and enabled, homed, its position error is reset, or Klipper starts
- **THEN** its angle is read again at the next standstill before it is corrected

#### Scenario: Closed-loop angle reads don't agree
- **WHEN** a closed-loop driver's repeated angle reads at a standstill don't agree, or fall between the angles its step input can take
- **THEN** that motor isn't corrected until a later read succeeds, and the status says its angle couldn't be read
- **AND** no read is sent in a way that QIDI's closed-loop module treats as an encoder jump

### Requirement: Homing, probing and slow moves are never corrected
The correction SHALL shift no step of a homing or probing move, SHALL be zero at standstill, and SHALL fade in only above a low motor speed. With the correction off, or for a motor without a usable table, step output SHALL be identical to Valve Oil's Klipper without phase correction.

#### Scenario: Homing with the correction on
- **WHEN** the printer homes or probes while the correction is on
- **THEN** those moves' steps are the same as with the correction off

#### Scenario: Correction off
- **WHEN** the correction is off
- **THEN** the printer's step output is the same as without phase correction

### Requirement: Only the on/off switch runs during a print
`VO_PHASE_CORRECTION_RESTORE`, calibration and verification SHALL be refused while a print is running or paused. `VO_PHASE_CORRECTION_ENABLE` and `_DISABLE` SHALL also run from a print's G-code, so a test print can compare the correction off and on. Each SHALL wait for the toolhead to stop, then switch and read the drivers' counters at that standstill as it does at idle. The on/off choice SHALL persist across restarts.

#### Scenario: Operator restores or measures during a print
- **WHEN** the operator restores the previous profile, calibrates or verifies while a print is running or paused
- **THEN** the command fails with a message, and the correction stays as it was

#### Scenario: A print switches the correction
- **WHEN** a print's G-code runs `VO_PHASE_CORRECTION_DISABLE` or `VO_PHASE_CORRECTION_ENABLE` at a layer change
- **THEN** the toolhead stops, the correction switches, and the print goes on with the next move
- **AND** a counter that disagrees with the steps sent leaves that motor uncorrected until the next home

#### Scenario: Restart keeps the choice
- **WHEN** the operator switched the correction off and Klipper restarts
- **THEN** the correction stays off until the operator switches it on

### Requirement: Measurement and analysis don't burden Klipper
While calibrating or verifying, Klipper's process SHALL hold no accelerometer sample beyond the batch it is writing and SHALL load no numeric library for the analysis. The analysis SHALL run in a separate low-priority process, and Klipper SHALL keep serving other requests while it waits.

#### Scenario: Long calibration
- **WHEN** a calibration records for many minutes
- **THEN** Klipper's memory doesn't grow with the samples recorded, and its main loop isn't held by the analysis

### Requirement: Phase correction in Valve Oil UI
Tune → Motion SHALL show a Phase correction card when phase correction is configured. It SHALL show each motor's correction state and why a motor isn't corrected, switch the correction on and off, start calibration and verification after a confirmation naming the moves and duration, stop a running measurement, and restore the previous profile. Its actions SHALL be disabled while the printer prints or is busy.

#### Scenario: Operator calibrates from the card
- **WHEN** the operator starts a calibration from the card and confirms
- **THEN** the card shows live progress, the motor, speed and direction being measured, and the vibration measured so far
- **AND** when it ends, the new calibration report opens

#### Scenario: Unavailable printer
- **WHEN** phase correction is unavailable on the printer
- **THEN** the card shows the reason and offers no action

### Requirement: Past phase correction reports
The card SHALL list past calibration and verification reports newest first, with open, download and delete.

#### Scenario: Operator deletes a report
- **WHEN** the operator deletes a report and confirms
- **THEN** the report is removed from the list and from `config/vo_phase_correction/`, and the profile is untouched

### Requirement: Phase correction charts are drawn from report data
Valve Oil UI SHALL draw every phase correction chart from the saved reports and profile, with no images generated on the printer. Each chart SHALL have a one-line plain-language caption, follow the light and dark themes, distinguish before and after or off and on without relying on colour alone, and skip animation when the browser asks for reduced motion.

#### Scenario: Operator opens a calibration report
- **WHEN** the operator opens a calibration report
- **THEN** the card shows per motor the headline expected reduction, the vibration by harmonic, direction and speed before and after, each harmonic's vibration by speed before and after, and the stored correction by speed and direction

#### Scenario: Operator opens a verification report
- **WHEN** the operator opens a verification report
- **THEN** the card shows per motor the headline vibration removed, motor-harmonic vibration by speed off and on, the change per speed with confidence intervals for motor harmonics and for all vibration above 20 Hz, the off and on spectra at a chosen speed with the motor harmonics marked, and the off/on change over speed and frequency

#### Scenario: Operator explores how the correction works
- **WHEN** the operator opens the explanation view on a calibrated printer
- **THEN** the card shows, from the profile, the motor's ripple over one electrical cycle and the correction applied against it, at a motor speed the operator picks, without moving the printer

### Requirement: Closed-loop drivers are corrected at the harmonics that stay put
On the Max 4's closed-loop drivers, calibration, verification and the correction SHALL cover the second and fourth harmonics only. Their first harmonic changes with each driver boot and drifts as the printer warms, so a saved correction can't follow it. A profile SHALL stay valid across Klipper restarts and power cycles without a new measurement.

#### Scenario: Max 4 calibration completes
- **WHEN** the operator calibrates a homed, idle Max 4
- **THEN** each motor is measured and corrected at its second and fourth harmonics, and the profile is saved and switched on as on other printers

#### Scenario: After a power cycle
- **WHEN** the Max 4 is switched off and on after calibration
- **THEN** the correction applies after the first home, with no measurement
