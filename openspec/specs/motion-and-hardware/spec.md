# motion-and-hardware Specification

## Purpose

How each printer moves and homes within its hardware: guarded motion, speed limits, step-loss and homing checks,
per-printer motion and fans, and motors off between prints.

## Requirements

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

### Requirement: X/Y top speed within each motor's limit
On the Max 4, the toolhead top speed SHALL keep every CoreXY motor at or below 800 mm/s of belt in any direction: `max_velocity`, Z tilt `speed`, and bed mesh `speed` SHALL be at most 565 mm/s, Valve Oil macros and guarded speed patches SHALL not move X/Y faster than that, and `SET_VELOCITY_LIMIT VELOCITY=` SHALL not raise the limit above the configured `max_velocity`.

#### Scenario: Top speed and probing travel are capped
- **WHEN** install or update finds `max_velocity` at QIDI's 800, Z tilt or bed mesh `speed` at QIDI's 150 or this project's earlier 600, or any of them above 565, including an operator's own value
- **THEN** each becomes 565
- **AND** uninstall restores the value each had before install

#### Scenario: Lower operator speeds are kept
- **WHEN** an operator's `max_velocity`, Z tilt `speed`, or bed mesh `speed` is at or below 565 and differs from QIDI's and this project's values
- **THEN** install and update leave it unchanged

#### Scenario: A higher velocity request is lowered
- **WHEN** a slicer, macro, or console command sets `SET_VELOCITY_LIMIT VELOCITY=` above the configured `max_velocity`, including through QIDI's `M203`
- **THEN** the limit becomes the configured `max_velocity` and the console says so
- **AND** a request at or below it, and requests that set only acceleration or corner velocity, are applied unchanged

### Requirement: X/Y step-loss monitor
The X/Y step-loss monitor SHALL be on unless its saved variable turns it off while recovery is off, and SHALL stay inert on printers without QIDI's closed-loop X/Y drivers. While on, it SHALL report an X or Y motor slip from the drivers' position error, measured against a baseline taken after each home, and SHALL send the drivers nothing but the position-error query. Correcting Klipper's position for a slip SHALL stay off until its own saved variable enables it.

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

#### Scenario: Recovery keeps the monitor on
- **WHEN** `vo_step_loss_recovery` is on and `vo_step_loss_monitor` is saved off
- **THEN** the monitor still reads the motors, and Valve Oil UI shows the monitor on and doesn't let it be turned off until recovery is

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

### Requirement: Position-error replies stay out of klippy.log
On printers with QIDI's closed-loop X/Y drivers, `klippy.log` SHALL get no line for each position-error reply, and QIDI's other closed-loop lines SHALL stay.

#### Scenario: Position-error replies stay out of klippy.log
- **WHEN** a closed-loop X/Y driver answers a position-error query, the monitor's or another's
- **THEN** `klippy.log` gets no `$0x39` line for it, and every reader of the reply still gets it
- **AND** QIDI's lines for other replies, such as `$0x37`, `$0x40`, `$0x55`, and `$0x56`, and its status, version, upgrade, and error lines, are logged as before

### Requirement: X/Y homes keep the bed mesh
Valve Oil's homing SHALL clear the active bed mesh only for a home that includes Z, on every printer, so a paused print whose X and Y are homed resumes on the mesh it started with.

#### Scenario: X and Y homed without Z
- **WHEN** X, Y, or both are homed without Z
- **THEN** the active bed mesh stays loaded

#### Scenario: A home that includes Z
- **WHEN** a home includes Z
- **THEN** the active bed mesh is cleared before homing

### Requirement: A home counts as homed only what it homed
Valve Oil's homing SHALL leave an axis it didn't home counted as homed only if it was homed before, on every printer, so a position Klipper never measured isn't taken as known.

#### Scenario: X and Y homed with Z not homed
- **WHEN** X, Y, or both are homed while Z isn't homed, as after the motors were turned off
- **THEN** Z is still not homed afterwards, and a Y-only home, or an X-only home with Y homed, leaves the other of them as it was
- **AND** an X-only home with Y not homed homes Y too, and on the Max 4 an X-only home always homes Y with it

### Requirement: X/Y homing guard
On printers with QIDI's closed-loop X/Y drivers, the X/Y homing guard SHALL stop an X or Y homing touch whose motor falls behind before its driver reports the end of the axis, and QIDI's closed-loop homing SHALL back off and touch again, homing X first when Y is stopped twice. The guard SHALL be on unless its saved variable turns it off, and during a homing move SHALL send only the position-error query, and only to the other X/Y motor's driver.

#### Scenario: Touches are no longer than the axis
- **WHEN** a closed-loop X or Y touch starts
- **THEN** it drives no further than the axis range (`position_max` minus `position_min`) and 6 mm, whether or not the guard is on
- **AND** a touch after a back-off may drive that far too, so a touch the driver ended away from the frame is followed by one that reaches it

#### Scenario: Blocked touch is stopped and retried
- **WHEN** the guard is on and, during an X or Y homing move, the other X/Y motor's position error is at least 8 electrical cycles (8192 counts) from its first read in that move
- **THEN** the guard triggers the move's endstop trsync from the host, so the mainboard stops the motors at once
- **AND** homing takes the toolhead to be at the end of that axis, backs off by `homing_retract_dist`, arms the driver again, and repeats the touch
- **AND** the console says the touch was stopped, how far the motor fell behind, and that the axis is homing again

#### Scenario: Second blocked Y touch homes X first
- **WHEN** the repeated Y touch is stopped the same way and X has not homed during this Y home
- **THEN** homing backs off Y by `homing_retract_dist`, homes X, and repeats the Y touch with X at its homed position
- **AND** the console says X homes before Y homes again

#### Scenario: Blocked touches that recovery did not clear fail homing
- **WHEN** the repeated X touch is stopped the same way, the Y touch after X homed is stopped, or a repeated Y touch is stopped after X homed during this Y home
- **THEN** homing fails with an error that names the axis, says it happened twice or again after homing X, and asks to check for obstructions and belt tension

#### Scenario: Failed touch leaves the drivers in working mode
- **WHEN** a closed-loop X or Y touch, or arming the drivers for it, raises an error, whether from the guard, a missing trigger, or anything else
- **THEN** homing runs QIDI's recover script (`SET_HOMING_STATE` 2 and `SET_HOMING_MODE` 2 on both X/Y drivers) before the error propagates
- **AND** an error from the recover script is logged and the touch's own error is the one reported
- **AND** a touch that succeeds runs the recover script once, as QIDI's homing does

#### Scenario: Drivers stop answering during a touch
- **WHEN** the guard is on and two position-error queries in a row go unanswered during an X or Y homing move
- **THEN** the guard triggers the move's endstop trsync from the host
- **AND** homing fails at once, without another touch, with an error saying the motor drivers stopped answering

#### Scenario: Touch ending normally
- **WHEN** the driver ends an X or Y homing move before the motor falls 8 cycles behind
- **THEN** the guard changes nothing about homing
- **AND** `klippy.log` gets one line for the move with the number of reads, unanswered requests, the time to the first reply, the first reading, and the largest deviation in counts and millimeters of belt

#### Scenario: Guard off or unsupported
- **WHEN** the saved variable `vo_homing_guard` is false, the move homes Z or probes, or the printer has no QIDI closed-loop X/Y drivers
- **THEN** the guard sends the drivers nothing and homing behaves as without it

#### Scenario: Motor firmware upgrade starts during a touch
- **WHEN** QIDI's `cl_interface` reports a closed-loop motor firmware upgrade in progress (`is_any_upgrading()`) as an X or Y homing move starts, or before any position-error query during the move
- **THEN** the guard sends the drivers nothing more during that move and doesn't stop it for unanswered queries
- **AND** `klippy.log` gets one line for the move saying the guard isn't watching it because a motor upgrade is running

### Requirement: X/Y homing arm check
On printers with QIDI's closed-loop X/Y drivers, while the X/Y homing guard is on, an X or Y homing touch SHALL start only once the drivers have confirmed QIDI's arm frames, asking the homing driver only while the toolhead is at rest.

#### Scenario: Touch starts once the drivers are armed
- **WHEN** the guard is on and QIDI's homing arms the drivers for an X or Y touch (`SET_HOMING_STATE` 1 on both X/Y drivers, `SET_HOMING_MODE` 1 on the homing driver)
- **THEN** the touch starts only after both drivers have acknowledged the homing state and the homing driver has acknowledged the homing mode
- **AND** on driver firmware `03.01.10.15`, only after the homing driver reports its end-of-axis detector armed and started since the arm, with no detection since
- **AND** a homing driver still armed from an earlier touch is disarmed (`SET_HOMING_MODE` 2) before the arm
- **AND** `klippy.log` gets one line saying the axis was armed and how long the drivers took to reply

#### Scenario: Drivers don't confirm the arm
- **WHEN** that confirmation doesn't come within the wait
- **THEN** homing arms once more and the console says the driver didn't confirm homing mode and is being armed again
- **AND** when the second arm isn't confirmed either, homing fails before the toolhead moves, with an error that names the axis and what was missing and asks to check the motor cables

#### Scenario: Motor firmware upgrade running at the arm
- **WHEN** QIDI's `cl_interface` reports a closed-loop motor firmware upgrade in progress as QIDI's homing arms the drivers for an X or Y touch
- **THEN** homing fails before the toolhead moves, with an error saying a motor firmware upgrade is running

### Requirement: G28 with several X/Y axes homes each
On Valve Oil's Klipper, a CoreXY `G28` that names several axes SHALL home each of them in turn, X, then Y, then Z, as upstream Klipper does. QIDI's Z homing retries SHALL apply to Z only. QIDI's Klipper keeps its own behavior, where only the last axis given homes.

#### Scenario: G28 X Y
- **WHEN** `G28 X Y` runs on Valve Oil's Klipper on a CoreXY printer, with no homing macro splitting the axes
- **THEN** X homes, then Y homes, and both are marked homed

#### Scenario: Z homing retry
- **WHEN** a `G28` that includes Z fails with no trigger on the Z endstop
- **THEN** Z homing is retried up to QIDI's five times, and the other axes home once as before

### Requirement: Plus 5 motion follows its own hardware
On the Plus 5, Valve Oil's macros SHALL use the Plus 5's homing sequence, positions, cutter, wiper, and waste-chute coordinates under the same macro names as on the Max 4, and SHALL issue no QIDI closed-loop driver command.

#### Scenario: Plus 5 homing uses QIDI's sensorless currents without staging moves
- **WHEN** X or Y homes on a Plus 5
- **THEN** X and Y don't move before they home, and a full or X/Y home touches Y, X, Y, and X, as on every printer
- **AND** both X/Y drivers use QIDI's homing current during the home, `run_current` is restored afterwards, and each axis backs off as QIDI's Plus 5 macros do
- **AND** no closed-loop homing mode or enforce-mode command is sent

#### Scenario: Plus 5 nozzle moves stay within its travel
- **WHEN** Valve Oil's cut, wipe, chute, park, or print-start moves run on a Plus 5
- **THEN** they use the Plus 5's coordinates, all inside its configured X −7–326 and Y −5–340 travel

#### Scenario: Plus 5 rear moves stay inside the chute window
- **WHEN** a Valve Oil macro or a project Plus 5 slicer pack moves the toolhead behind Y 320 on a Plus 5
- **THEN** the toolhead stays between X 75 and X 231 for the whole move, including where it crosses Y 320
- **AND** a move from behind Y 320 onto the bed comes straight forward to Y 320 first, including the travel after a filament change, pause, or cancelled part, and before probing

#### Scenario: Plus 5 cut presses the cutter once
- **WHEN** the filament is cut on a Plus 5, by QIDI's tool change and unload or by Valve Oil's macros
- **THEN** the toolhead presses the Plus 5 cutter once at QIDI's Plus 5 cutter speed, 83 mm/s, without QIDI's held presses, as every printer's cut does

#### Scenario: Plus 5 chute approach is fast up to the chute entrance
- **WHEN** QIDI's or Valve Oil's move to the waste chute runs on a Plus 5
- **THEN** from the bed the toolhead moves in one diagonal move at the Plus 5's top speed to the chute entrance at X 77 Y 320, then pushes from Y 320 into the chute

#### Scenario: Max 4 chute approach is one straight move to the chute entrance
- **WHEN** QIDI's or Valve Oil's move to the waste chute runs on a Max 4 from the bed
- **THEN** the toolhead moves in one diagonal move at the Max 4's top speed to the chute entrance at X 116 Y 383, then pushes in to Y 403 and slides along the chute to X 135, as QIDI's Max 4 macros do

#### Scenario: Plus 5 mainboard fan runs with the X/Y motors
- **WHEN** any X, Y, or Z motor is on on a Plus 5
- **THEN** the mainboard fan runs, where QIDI ran it only with the Z motors

#### Scenario: Plus 5 X/Y drivers switch at 400 V/µs
- **WHEN** Klipper starts on a Plus 5 with Valve Oil installed
- **THEN** both TMC2240 X/Y drivers run with `slope_control` 2, and QIDI's `printer.cfg` driver sections are unchanged

#### Scenario: Plus 5 top speed and probing travel are 450 mm/s
- **WHEN** install or update runs on a Plus 5
- **THEN** `max_velocity` at QIDI's 600 or this project's earlier 400, Z tilt `speed` and bed mesh `speed` at QIDI's 150 or this project's earlier 565 or 400, and any of them above 450, including an operator's own value, become 450
- **AND** a different value at or below 450 is left unchanged
- **AND** uninstall restores QIDI's value where this project set it, and otherwise the value the operator had

#### Scenario: Plus 5 slicer start uses its own prime line
- **WHEN** a print sliced with the project's Plus 5 OrcaSlicer or QIDI Studio pack starts
- **THEN** its start path follows the Plus 5 start-print contract, including the Plus 5 prime line and `M1006 Z` temperature compensation

### Requirement: Plus 5 and Smart 5 extruder current
On the Plus 5 and Smart 5, Valve Oil SHALL run the extruder motor at 0.7 A, below QIDI's 0.857 A, so its toolhead driver doesn't overheat in a hot chamber.

#### Scenario: Extruder runs at 0.7 A
- **WHEN** Klipper starts on a Plus 5 or Smart 5 with Valve Oil installed
- **THEN** the TMC2209 extruder driver's `run_current` is 0.7 A, where QIDI set 0.857 A

#### Scenario: An install at 0.6 A moves to 0.7 A
- **WHEN** Valve Oil is installed over a release that set the extruder to 0.6 A (26.11.23.3 to 26.11.29.1)
- **THEN** the extruder's `run_current` becomes 0.7 A
- **AND** uninstall puts back QIDI's 0.857 A

### Requirement: Smart 5 motion follows its own hardware
On the Smart 5, Valve Oil's macros SHALL use the Smart 5's homing sequence, positions, cutter, wiper, scrape, and waste-chute coordinates under the same macro names as on the other printers, and SHALL issue no TMC driver or QIDI closed-loop driver command.

#### Scenario: Smart 5 homing uses QIDI's touches without staging moves
- **WHEN** X or Y homes on a Smart 5
- **THEN** X and Y don't move before they home, and a full or X/Y home touches Y, X, Y, and X, as on every printer
- **AND** each axis's first touch is QIDI's single touch at QIDI's homing current and its second QIDI's checked second homing, and each backs off 20 mm
- **AND** no `SET_TMC_CURRENT`, closed-loop homing mode, or enforce-mode command is sent

#### Scenario: Smart 5 nozzle moves stay within its travel
- **WHEN** Valve Oil's cut, wipe, chute, scrape, park, or print-start moves run on a Smart 5
- **THEN** they use the Smart 5's coordinates, all inside its configured X −2–185 and Y −4–200 travel

#### Scenario: Smart 5 rear moves stay inside its chute window
- **WHEN** a Valve Oil macro or a project Smart 5 slicer pack moves the toolhead behind Y 180 on a Smart 5
- **THEN** the toolhead stays between X 66 and X 100 for the whole move, including where it crosses Y 180
- **AND** a move from behind Y 180 onto the bed comes straight forward to Y 180 first, including the travel after a filament change, pause, or cancelled part, and before probing

#### Scenario: Smart 5 leaves the chute after a finished load, unload, eject, cancel, or print end
- **WHEN** a QIDI Box or external spool load, unload, or eject finishes at the waste chute between prints, from Valve Oil UI, the VO screen, or the console, or `CANCEL_PRINT` parks at the chute, or a print ends with Valve Oil's end G-code
- **THEN** the toolhead then comes straight forward along Y, keeping X, to Y 169, clear of the rear window
- **AND** a filament change or unload during a print that goes on printing, and a flow that pauses for the operator, waits for filament, or is stopped stay at the chute

#### Scenario: Smart 5 rear-bed scrape follows the probed strip height
- **WHEN** Valve Oil's print start scrapes the nozzle behind the bed on a Smart 5
- **THEN** it probes the strip once and scrapes 0.1 mm above the probed height, as QIDI's Smart 5 nozzle clean does

#### Scenario: Smart 5 top speed and probing travel are 350 mm/s and homing values stay at QIDI's
- **WHEN** install or update runs on a Smart 5
- **THEN** `max_velocity` at QIDI's 400 and bed mesh `speed` at QIDI's 150, or either above 350, including an operator's own value, become 350, and a lower one is kept
- **AND** uninstall puts back the values it changed, while they are still 350
- **AND** X/Y homing speeds and retract distances, and Z homing retract keep the Smart 5's own values

#### Scenario: Smart 5 slicer start keeps the prime line clear of the cutter
- **WHEN** a print sliced with the project's Smart 5 OrcaSlicer or QIDI Studio pack starts
- **THEN** its start path follows the Smart 5 start-print contract, with no chamber command, and the prime line stays at or left of X 160 whichever way it runs

### Requirement: Motors off between prints
Valve Oil configuration SHALL turn the motors off with `M84` once nothing has moved or run for the minutes `vo_motors_off_minutes` sets, unless a print is running or paused, and the console SHALL say so. It SHALL NOT change heaters, fans, or QIDI's idle timeout, and SHALL NOT move the bed first.

#### Scenario: Idle after a move
- **WHEN** a home, a manual move, or a calibration ends and nothing moves or runs for the set minutes with no print running or paused
- **THEN** `M84` runs once and the console says the motors are off
- **AND** heater targets and fan speeds are unchanged

#### Scenario: Activity restarts the count
- **WHEN** something moves or a command runs before the time is up
- **THEN** the count starts again after it ends

#### Scenario: A print in progress
- **WHEN** a print is running or paused
- **THEN** the motors stay on however long nothing moves

#### Scenario: Something may still need the motors
- **WHEN** the time is up while a command runs, a manual Z calibration is open, QIDI's Box code runs a flow or a tool change, or a Box slot motor is still turning
- **THEN** the motors turn off only once that has ended

#### Scenario: Motors already off
- **WHEN** every motor is already off when the time is up
- **THEN** nothing runs and the console says nothing

### Requirement: Motors off setting
The saved variable `vo_motors_off_minutes` SHALL be `0`, `5` (the default), `10`, `30`, or `60`, and any other value SHALL count as `5`. A change SHALL apply from the next move or command. Valve Oil UI and the VO screen SHALL show it in Settings → Printer as Never, 5, 10, 30, and 60 minutes.

#### Scenario: Never
- **WHEN** `vo_motors_off_minutes` is `0`
- **THEN** the motors stay on until QIDI's idle timeout or the end of a print turns them off

#### Scenario: A value the settings don't offer
- **WHEN** `vo_motors_off_minutes` is `15`
- **THEN** the motors turn off after 5 minutes, and Valve Oil UI and the VO screen show 5 minutes

### Requirement: Max 4 hotend fan pin
On the Max 4, Valve Oil's configuration SHALL let the saved variable `vo_hotend_fan_pin` choose the hotend fan's toolhead board pin, `THR:PA15` (QIDI's) or `THR:PB10`, in any letter case, taking effect when Klipper next starts. Without the variable `printer.cfg`'s pin SHALL be used as written, and `THR:PB10` there SHALL be saved as the variable once Klipper is ready. Any other value SHALL be ignored with a `klippy.log` warning. Valve Oil UI SHALL show the setting on the Max 4 only.

#### Scenario: Fan wired to PB10
- **WHEN** `vo_hotend_fan_pin` is `thr:pb10` and Klipper starts
- **THEN** the hotend fan runs on `THR:PB10`, and its speed is still checked on QIDI's tachometer pin

#### Scenario: Unset or QIDI's pin
- **WHEN** `vo_hotend_fan_pin` is unset, or `thr:pa15`
- **THEN** the hotend fan uses `printer.cfg`'s pin when unset, and `THR:PA15` when set to it

#### Scenario: Unusable value
- **WHEN** `vo_hotend_fan_pin` is any other value
- **THEN** the hotend fan uses `printer.cfg`'s pin and `klippy.log` says the value was ignored

#### Scenario: Hand-edited pin
- **WHEN** `vo_hotend_fan_pin` is unset and `printer.cfg` has `THR:PB10` when Klipper starts
- **THEN** the hotend fan runs on `THR:PB10`, `vo_hotend_fan_pin` is saved as `thr:pb10` once Klipper is ready, and Valve Oil UI shows **THR:PB10**

#### Scenario: Survives updates
- **WHEN** Valve Oil updates, or a QIDI firmware update resets `printer.cfg` and `saved_variables.cfg`
- **THEN** the saved choice is still in effect after the next Klipper start

### Requirement: Max 4 mainboard fan speed
On the Max 4, Valve Oil's configuration SHALL let the saved variable `vo_board_fan_speed` set the mainboard fan (`controller_fan board_fan`) speed in %, from 60 to 100, within about a second of the variable changing and without a restart. Where `printer.cfg` leaves the fan's idle speed to follow its speed, the idle speed SHALL follow too. Without the variable, or with any other value, the fan SHALL keep `printer.cfg`'s speeds. Valve Oil UI SHALL show the setting on the Max 4 only.

#### Scenario: Faster mainboard fan
- **WHEN** `vo_board_fan_speed` is saved as `80` while the Z motors are on
- **THEN** the mainboard fan runs at 80% within about a second, and again at the next Klipper start

#### Scenario: Unusable value
- **WHEN** `vo_board_fan_speed` is below `60`, above `100`, or not a number
- **THEN** the fan keeps `printer.cfg`'s speed and `klippy.log` says the value was ignored

#### Scenario: Setting removed
- **WHEN** `vo_board_fan_speed` was applied and is then removed
- **THEN** the fan goes back to `printer.cfg`'s speed

### Requirement: Q2 motion follows its own hardware
On the Q2, Valve Oil's macros SHALL use QIDI's Q2 homing sequence, positions, wiper, and scrape moves, and QIDI's Q2 cutter and waste-chute positions, under the same macro names as on the other printers, at QIDI's Q2 speeds and accelerations except in the common moves, which keep their own speeds and accelerations up to the Q2's top speed, QIDI's fastest Q2 travel speed, and SHALL issue no QIDI closed-loop driver command.

#### Scenario: Q2 homing keeps QIDI's sequence without staging moves
- **WHEN** X or Y homes on a Q2
- **THEN** X and Y don't move before they home, and a full or X/Y home touches Y, X, and Y, as QIDI's Q2 does, and then X again, as on every printer
- **AND** both X/Y drivers use QIDI's 0.9 A homing current during each home, `run_current` is restored afterwards, and each axis backs off 10 mm as QIDI's Q2 macros do
- **AND** a full home first lowers the bed 5 mm and waits 2 seconds, as QIDI's does
- **AND** an axis a full home has given a made-up position counts as unhomed until a home finds it, so X alone homes Y first while Y's position is made up, and Z alone is a full home while X's or Y's is, and a lazy home (`G28 O`, as before the cut and the move to the chute, QIDI's names included) homes it again; a lazy home left with Z and one of X and Y is a full home

#### Scenario: Q2 cut presses at QIDI's cutter position
- **WHEN** the filament is cut on a Q2, by QIDI's tool change and unload or by Valve Oil's macros
- **THEN** the toolhead homes only X and Y if they aren't homed, and presses the front-left cutter once to QIDI's X -0.5, without QIDI's second press and 1 second holds, as every printer's cut does

#### Scenario: Q2 stock-named cut and chute moves set absolute positioning
- **WHEN** the stock-named cutter macro `CUT_FILAMENT_1` or chute macro `MOVE_TO_TRASH` runs on a Q2
- **THEN** it switches to absolute positioning before its moves and leaves absolute positioning set for its caller
- **AND** it otherwise leaves the same modal state as stock

#### Scenario: Q2 nozzle moves stay within its travel
- **WHEN** Valve Oil's cut, wipe, chute, scrape, park, or print-start moves run on a Q2
- **THEN** they use QIDI's Q2 coordinates, all inside its configured X −1–275 and Y −1–295 travel

#### Scenario: Q2 rear moves stay inside QIDI's chute range
- **WHEN** a Valve Oil macro or a project Q2 slicer pack moves the toolhead behind Y 270 on a Q2
- **THEN** the toolhead stays between X 85 and X 180, and behind Y 283 no further right than X 141.5, just past QIDI's scrape arcs, which reach X 141.2

#### Scenario: Q2 Z tilt starts from QIDI's first Z tilt point
- **WHEN** Valve Oil's Box print start or the bed soak test moves the toolhead for Z tilt on a Q2
- **THEN** it moves to X 10 Y 137, QIDI's first Z tilt point

#### Scenario: Q2 mainboard fan runs with the X/Y motors
- **WHEN** any X, Y, or Z motor is on on a Q2
- **THEN** the mainboard fan runs, where QIDI ran it only with the Z motors

#### Scenario: Q2 X/Y drivers switch at 400 V/µs
- **WHEN** Klipper starts on a Q2 or Q2C with Valve Oil installed
- **THEN** both TMC2240 X/Y drivers run with `slope_control` 2, and QIDI's `printer.cfg` driver sections are unchanged

#### Scenario: Q2 top speed is QIDI's fastest Q2 travel and homing values stay at QIDI's
- **WHEN** install or update runs on a Q2
- **THEN** `max_velocity` at QIDI's 600, or any value above 500, including an operator's own value, becomes 500, the fastest X/Y travel in QIDI's Q2 macros, and a lower one is kept
- **AND** uninstall puts back the value it changed, while it is still 500
- **AND** X/Y homing speeds and Z homing retract keep the Q2's own values

#### Scenario: Q2 probing travel runs at the measured speed
- **WHEN** install or update runs on a Q2
- **THEN** a Z tilt `speed` of QIDI's 150 and a bed mesh `speed` of QIDI's 100 become 500
- **AND** another `speed` above 500 in either is lowered to 500, and a lower one is kept
- **AND** uninstall puts back the values it changed, while they are still 500

#### Scenario: Q2 X/Y moves run no faster than QIDI's Q2 travel
- **WHEN** a Valve Oil macro, the bed soak test, or a project Q2 slicer pack moves X or Y on a Q2
- **THEN** no move's feed rate is above the fastest X/Y travel in QIDI's Q2 macros, 500 mm/s in its `PRINT_START`
- **AND** the travel to the Z tilt wait of a Box print start or the bed soak test runs at that 500 mm/s, where the other printers' macros ask for 565 mm/s
- **AND** the travel to the Z-home point before every Z home runs at QIDI's speed for it in its Q2 `homing_override`, 130 mm/s

#### Scenario: Q2 slicer start follows its contract
- **WHEN** a print sliced with the project's Q2 OrcaSlicer or QIDI Studio pack starts
- **THEN** its start path follows the Q2 start-print contract, with no `M1006` nozzle-temperature Z compensation, which the Q2 lacks
- **AND** print start clears the resume temperature `RESUME_PRINT` kept from an earlier pause
- **AND** the prime line and every pack move keep out of the front-left corner QIDI's Q2 slicer profile keeps clear for the cutter

### Requirement: Z homing's check stops
After Z homes, QIDI's check touches the bed twice and repeats while the two touches disagree by 0.03 mm or more. Valve Oil SHALL fail homing with an error after 10 such pairs in a row instead of repeating them without end, and SHALL keep QIDI's check and its re-zero of the bed sensor until then.

#### Scenario: The touches agree within 10 pairs
- **WHEN** a checking pair agrees within 0.03 mm before 10 pairs in a row have disagreed
- **THEN** Z homes as it does with QIDI's check

#### Scenario: The touches never agree
- **WHEN** 10 checking pairs in a row disagree by 0.03 mm or more
- **THEN** homing fails with an error saying how far the last pair disagreed, and Z isn't moved again

### Requirement: Every printer homes X and Y in the same order, clear of the rear
Valve Oil's homing SHALL touch Y, then X, then Y again, then X again in every full or X/Y home, on every supported printer, from anywhere the toolhead can be. Each touch SHALL keep the printer's own homing currents, back-offs, homing modes, and speeds, and on the Max 4 QIDI's closed-loop handling and the X/Y homing guard. X SHALL never move behind the bed's rear edge while it homes, where only the chute fits. The command order is the homing contracts' in `openspec/contracts/gcode-paths/`.

#### Scenario: A full or X/Y home from the chute
- **WHEN** the toolhead is in or at the waste chute, or anywhere on the bed, and a full or X/Y home runs
- **THEN** Y homes first, toward the front, so the toolhead comes straight forward out of the chute before X moves
- **AND** X then homes, and Y and X touch again, each backing off as the printer's homing does, and a full home goes on to Z

#### Scenario: X homed alone
- **WHEN** X homes alone, by `G28 X`, by a lazy home with Y homed and X not, as before the cut and the move to the chute, or by a QIDI Box flow
- **THEN** with Y homed and the toolhead behind the bed, the toolhead first comes straight forward along Y to the bed's rear edge, keeping X, then X homes
- **AND** with Y not homed, it is an X/Y home, Y first
- **AND** on the Max 4, whose homing gives both X and Y a made-up position, it is always an X/Y home

### Requirement: The beeper plays notes
Valve Oil configuration SHALL set the beeper's pin up to switch at a note's frequency in place of QIDI's on/off `[output_pin beeper]`, on every printer and firmware except the Max 4's `01.01.06.03` and `01.01.06.04`, whose `[smart_output_pin beeper]` needs QIDI's section. A beeper section the operator changed SHALL be left as it is, and Klipper SHALL NOT start with two sections for the beeper's pin. A beeper left on/off SHALL play every note at the buzzer's own pitch.

#### Scenario: A beeper the operator changed
- **WHEN** the operator changed `[output_pin beeper]` in `printer.cfg` and Valve Oil installs
- **THEN** the install leaves the section, Klipper starts, and `M300` beeps each note at the buzzer's own pitch

### Requirement: M300 plays a note
`M300 [S<Hz>] [P<ms>]` SHALL play a note on the beeper in the G-code stream on every printer, 1000 Hz for 100 ms by default, with `S0` a rest, and the commands after it SHALL wait for it as they do for `G4`. A note that starts as the one before it ends SHALL change pitch with no gap, and the same pitch twice SHALL sound as two notes. Every note and rest SHALL last at least 100 ms, and the beeper SHALL end off.

#### Scenario: A song in a print
- **WHEN** a print file holds a run of `M300` notes and rests between moves
- **THEN** the beeper plays each note's pitch for its length, the next move waits for the song, the print completes, and the beeper ends off

### Requirement: M300 never stops a print
`M300` SHALL NOT raise an error. A frequency outside 20 to 5000 Hz SHALL play at the nearest end, and an `S` or `P` that isn't a number SHALL take its default.

#### Scenario: A note out of range
- **WHEN** a print runs `M300 S99999 P20`
- **THEN** the beeper plays 5000 Hz for 100 ms and the print carries on

### Requirement: QIDI's chute wipe and stream delay sweep start clear of the rear
QIDI's `WIPE_NOZZLE_DROP` SHALL start at the waste chute, and QIDI's `TEST_STREAM_DELAY` SHALL start in front of the printer's rear windows, on every printer, from anywhere the toolhead can be with X and Y homed. Sent where QIDI sends them, at the chute and over the bed, they SHALL run as QIDI's do.

#### Scenario: WIPE_NOZZLE_DROP away from the chute
- **WHEN** `WIPE_NOZZLE_DROP` runs with X and Y homed and the toolhead away from the chute, such as at the cutter
- **THEN** the toolhead moves to the chute the way Valve Oil's moves to the chute go, then QIDI's wipe runs
- **AND** at the chute, as QIDI's Box flows send it, nothing moves before QIDI's wipe

#### Scenario: TEST_STREAM_DELAY from behind the bed
- **WHEN** `TEST_STREAM_DELAY` runs above Z 5 with the toolhead behind the printer's rear windows, such as at the chute
- **THEN** the toolhead first comes straight forward along Y, keeping X, to where the moves to the chute leave the rear, then QIDI's sweep along X runs there
- **AND** in front of the rear windows the sweep runs at the toolhead's Y as QIDI's does, and below Z 5 it is refused as QIDI's is

### Requirement: Levelling and the mesh leave the chute first
`Z_TILT_ADJUST`, `BED_MESH_CALIBRATE`, and `SCREWS_TILT_CALCULATE` SHALL first bring the toolhead straight forward along Y, keeping X, to the bed's rear edge when X and Y are homed and the toolhead is behind it, whoever sends them. In front of the bed's rear edge they SHALL start as Klipper's do.

#### Scenario: Levelling from the chute
- **WHEN** the operator sends `Z_TILT_ADJUST` or `BED_MESH_CALIBRATE` with X and Y homed and the toolhead parked at the chute, such as right after a print
- **THEN** the toolhead first comes straight forward to the bed's rear edge, then travels to the first probe point
- **AND** with X and Y not homed, Klipper refuses the command's moves as before

### Requirement: Quiet hours run between two hours
With `vo_quiet_hours` saved on, quiet hours SHALL run from the hour `vo_quiet_hours_start` to the hour `vo_quiet_hours_end` on the printer's clock, in its time zone, across midnight when the end is earlier, and SHALL never run when the two are the same. They SHALL start and end within a second of the hour or of the setting changing, and a Klipper restart inside them SHALL start them again.

#### Scenario: Across midnight
- **WHEN** quiet hours are set from 22 to 8
- **THEN** they run at 23:00 and at 07:00, and not at noon

#### Scenario: The same hour
- **WHEN** the start and end hours are the same
- **THEN** quiet hours never run

### Requirement: Quiet hours slow a running print
While quiet hours run, a running print's moves along X or Y SHALL run at `vo_quiet_hours_speed` percent of the speed they ask for, and its acceleration SHALL be that percent of the acceleration the print last asked for, whatever M204 or SET_VELOCITY_LIMIT ACCEL it sends. Moves along Z or E alone, M220's speed factor, and moves outside a running print SHALL be unchanged. When they end or the print stops running, it SHALL get back the acceleration it last asked for.

#### Scenario: A print through the night
- **WHEN** quiet hours run from 22 to 8 at 50% and a print runs at 23:00
- **THEN** its moves along X or Y run at half their speed and its acceleration is half of what it asks for, while its retracts keep their speed
- **AND** at 08:00 its moves run at the speed and acceleration it asks for

#### Scenario: A paused print
- **WHEN** a print is paused inside quiet hours
- **THEN** moves the operator makes run at the speed they ask for

### Requirement: Quiet hours hold the exhaust fan down
While quiet hours run, the exhaust fan SHALL run no faster than `vo_quiet_hours_exhaust` percent, whether the print file or the operator asks for more. When they end, it SHALL get back the last speed asked for, unless it was turned down or off meanwhile. The part cooling, auxiliary, hotend, and board fans SHALL be unchanged.

#### Scenario: The print asks for more
- **WHEN** quiet hours with a 40% limit start while the exhaust fan runs at 100%
- **THEN** the fan runs at 40%, and at 40% again when the print asks for 80%
- **AND** when they end it runs at 80%

#### Scenario: Turned off meanwhile
- **WHEN** the exhaust fan is turned off inside quiet hours
- **THEN** it stays off when they end

### Requirement: Quiet hours keep the lights off
While quiet hours run with `vo_quiet_hours_lights` on, the chamber light and the RGB light SHALL turn off as they start and after a print with timelapse on, and SHALL be left as they are during a print with timelapse on. The load alert SHALL leave the RGB light alone. Each light that was on SHALL come back on when they end.

#### Scenario: Through the night
- **WHEN** quiet hours start with the chamber light on
- **THEN** it turns off, and turns back on when they end

#### Scenario: A print with timelapse on
- **WHEN** a print with timelapse on starts inside quiet hours with the lights off
- **THEN** the lights that were on come back on for the print, and go off again when it ends

### Requirement: Quiet hours silence the beeper
While quiet hours run with `vo_quiet_hours_beeper` on, the beeper SHALL play nothing, from M300, a pause, or the load alert, and a print SHALL carry on as it would with the beeper sounding.

#### Scenario: A song in the print file
- **WHEN** the print file plays M300 notes inside quiet hours
- **THEN** the beeper stays silent and the print carries on
