## ADDED Requirements

### Requirement: Valve Oil's Klipper keeps about 2 s of steps queued
While the toolhead moves, Valve Oil's Klipper SHALL send the boards motor steps 1.95 to 2.2 s before they run, and SHALL plan moves up to 2.5 s ahead, so a lone main-loop block shorter than 1.95 s leaves motion unbroken. Work a block leaves queued, such as an accelerometer's samples during a resonance test, holds the loop again afterwards and counts toward that time. QIDI's Klipper keeps its own lead.

#### Scenario: Main-loop block during motion
- **WHEN** Klipper's main loop is held for less than 1.95 s while the toolhead moves on Valve Oil's Klipper, and nothing holds it for long in the seconds after
- **THEN** the boards run every step on time and no step underrun is reported

#### Scenario: Block during a resonance test
- **WHEN** Klipper's main loop is held for 1.5 s during a resonance test, and the accelerometer's queued samples hold it again for 0.2–0.6 s at a time afterwards
- **THEN** the boards can run out of steps, and the underrun is reported as for any other

#### Scenario: Catching up after a block
- **WHEN** Klipper's main loop was held while the toolhead moves on Valve Oil's Klipper, and steps are now less than 1.7 s ahead of the boards
- **THEN** Klipper's next step generation sends steps up to 2.2 s ahead, or to the end of the planned moves if sooner, instead of a quarter second at a time

#### Scenario: Pause, cancel, or speed change during a print
- **WHEN** a print is paused or cancelled, or its speed or flow is changed
- **THEN** the change takes effect after the moves already planned, up to 2.5 s of them, as with QIDI's Klipper

### Requirement: Long main-loop blocks are logged
On Valve Oil's Klipper, Valve Oil's configuration SHALL log each block of Klipper's main loop by one task lasting 0.4 s or more, with its length and the calls the main thread was running during it.

#### Scenario: A long block
- **WHEN** Klipper's main loop is held by one task for 0.4 s or more
- **THEN** `klippy.log` gives the block's length and the three call stacks sampled most often during it, each with its share of the samples, innermost call first
- **AND** a block within 10 s of the last report is not reported itself and is counted in the next report

#### Scenario: QIDI's Klipper
- **WHEN** QIDI's Klipper runs
- **THEN** no block is logged this way

### Requirement: Step underruns are reported
On Valve Oil's Klipper, Valve Oil's configuration SHALL say in `klippy.log` and the console when the boards run out of steps while the toolhead has moves to make, and SHALL raise no printer warning for it.

#### Scenario: Block longer than the step lead during motion
- **WHEN** Klipper's main loop is held longer than the steps already sent while the toolhead moves, so steps are generated after their time has passed
- **THEN** `klippy.log` and the console say the boards ran out of steps, how late the first late steps were in milliseconds, and which of X, Y, Z, and the extruder were moving then
- **AND** an underrun within 10 s of the last report is not reported itself and is counted in the next report

#### Scenario: Motion after the toolhead was still
- **WHEN** the toolhead starts moving after it was still, or after the main loop was held while it was still
- **THEN** no underrun is reported

## MODIFIED Requirements

### Requirement: X/Y step-loss monitor
The X/Y step-loss monitor SHALL be on unless its saved variable turns it off, and SHALL stay inert on printers without QIDI's closed-loop X/Y drivers. While on, it SHALL report an X or Y motor slip from the drivers' position error, measured against a baseline taken after each home, and SHALL send the drivers nothing but the position-error query. Correcting Klipper's position for a slip SHALL stay off until its own saved variable enables it.

#### Scenario: Only position-error queries, one at a time
- **WHEN** the monitor is on and X and Y are homed with their motors on, outside homing and driver firmware upgrades
- **THEN** it sends each driver only the position-error query, through QIDI's closed-loop interface queue, with at most one of its requests outstanding
- **AND** it takes each motor's baseline from a read at rest after every X/Y home, after `RESET_MOTOR_POSITION_ERROR`, and after every cutter strike

#### Scenario: A read over the threshold is checked again at once
- **WHEN** a motor's position error is at least three quarters of an electrical cycle (768 of 1024 counts) from its baseline on one read
- **THEN** the monitor's next read is of that motor, sent no more than 0.1 s after the first read's reply, instead of the other motor's on its usual turn
- **AND** that read decides whether the motor slipped

#### Scenario: Slip during a print
- **WHEN** the monitor is on during a print, after print start, with recovery off, and a motor's position error is at least three quarters of an electrical cycle (768 of 1024 counts) from its baseline on two consecutive reads of that motor
- **THEN** the print pauses
- **AND** the console and Fluidd's warning banner name the motor and the slip in whole electrical cycles and millimeters of belt
- **AND** the warning stays until X and Y have both been homed since the slip

#### Scenario: Slip report names the block before it
- **WHEN** the monitor reports a slip on Valve Oil's Klipper
- **THEN** the console and `klippy.log` add the longest main-loop block of 0.1 s or more, and any step underrun, from 5 s before the first read over the threshold until the report, or say there was neither

#### Scenario: Underrun during X/Y motion
- **WHEN** a step underrun is reported while X or Y was moving and the monitor is on
- **THEN** the monitor reads both motors as soon as the late steps are due to have run, without waiting for their usual turns
- **AND** a print pauses, cancels, or recovers only for a slip those reads confirm

#### Scenario: Slip during print start
- **WHEN** the same slip occurs while QIDI's print status is `print_start`
- **THEN** the print is cancelled at once, breaking any heater wait, as Fluidd's cancel does, instead of pausing after the rest of the start sequence

#### Scenario: Recovery corrects the position once per print
- **WHEN** recovery is enabled and the same slip occurs during a print after print start, for the first time in that print
- **THEN** the nozzle retracts and lifts, and once the toolhead has stopped and each motor has answered twice more, Klipper's X/Y position moves by the net slip, taking each motor's slip as whole electrical cycles behind in the direction a +X move turns it, with `stepper_x` driving X+Y and `stepper_y` X−Y
- **AND** the toolhead returns to where the print's next move starts, lowers, and the print continues, and the warning clears
- **AND** a later slip in the same print, a slip while correcting, or motors that don't answer within 5 seconds pause the print instead, with the position left uncorrected when it couldn't be corrected

#### Scenario: Slip outside a print
- **WHEN** the same slip occurs with no print running
- **THEN** the console and warning banner report it and nothing pauses

#### Scenario: Slip during a resonance test
- **WHEN** the same slip occurs while `SHAPER_CALIBRATE` or `TEST_RESONANCES` runs
- **THEN** the console also names the axis under test and says the toolhead is off position until X and Y are homed
- **AND** when Valve Oil's resonance test runs, on either Klipper, it names the test frequencies between the motor's last read within the threshold and its first read over it, and says the test's results above the lower of those frequencies may be wrong
- **AND** when QIDI's own resonance test runs because sweeping is off, it says the test's results may be wrong
- **AND** the test carries on

#### Scenario: Motion, single spikes, and homing offsets are not slips
- **WHEN** a motor's position error swings during motion and returns, exceeds the threshold on a single read, or takes a new whole-cycle offset from an X/Y home or `RESET_MOTOR_POSITION_ERROR`
- **THEN** no slip is reported and the print continues

#### Scenario: A cutter strike is not a slip
- **WHEN** `_VO_CUTTER_STRIKE` presses the cutter, by hand, in a filament change, or in a QIDI Box flow
- **THEN** the monitor sends no query from the strike's start until 0.25 s after the print time its last queued move ends, including the move off the cutter, also when the strike fails
- **AND** it drops each motor's baseline and takes a new one from a read at rest afterwards, so a whole-cycle offset the strike leaves is not reported as a slip

#### Scenario: Disabled or unsupported monitor sends nothing
- **WHEN** the saved variable is false, X or Y is not homed, or the printer has no QIDI closed-loop X/Y drivers
- **THEN** the monitor sends nothing to the drivers
