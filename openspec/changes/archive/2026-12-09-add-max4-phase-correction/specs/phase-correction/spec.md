## MODIFIED Requirements

### Requirement: Phase correction is available where it can work
Phase correction SHALL be available only under Valve Oil's Klipper, with a configured accelerometer, on printers whose X and Y motors have one of two kinds of driver:
- Trinamic drivers with a readable microstep counter.
- The Max 4's closed-loop drivers on a firmware, work mode and step filter whose angle read is known.

Elsewhere, its commands SHALL refuse without motion, and its status SHALL name the reason.

#### Scenario: Printer that can't use it
- **WHEN** the printer runs QIDI's Klipper, or its X or Y motor has neither kind of driver (Smart 5), or a Max 4 closed-loop driver reports another firmware, work mode or step filter
- **THEN** every phase correction command fails before any motion with a message naming the reason
- **AND** the status reports phase correction as unavailable with that reason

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

## ADDED Requirements

### Requirement: Closed-loop drivers are corrected at the harmonics that stay put
On the Max 4's closed-loop drivers, calibration, verification and the correction SHALL cover the second and fourth harmonics only. Their first harmonic changes with each driver boot and drifts as the printer warms, so a saved correction can't follow it. A profile SHALL stay valid across Klipper restarts and power cycles without a new measurement.

#### Scenario: Max 4 calibration completes
- **WHEN** the operator calibrates a homed, idle Max 4
- **THEN** each motor is measured and corrected at its second and fourth harmonics, and the profile is saved and switched on as on other printers

#### Scenario: After a power cycle
- **WHEN** the Max 4 is switched off and on after calibration
- **THEN** the correction applies after the first home, with no measurement
