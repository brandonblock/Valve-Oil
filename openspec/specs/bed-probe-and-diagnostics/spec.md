# bed-probe-and-diagnostics Specification

## Purpose

Checking the bed, the probe, and the printer's health: bed soak, probe and load-cell checks, the Z offset, pending
configuration, and the diagnostics check.

## Requirements

### Requirement: Probe Z offset back at QIDI's value once
The first install or update SHALL leave printer.cfg's `[probe_air]` `z_offset` at its firmware's stock value, with no SAVE_CONFIG copy, and record the check in `~/printer_data/.vo_probe_offset_reset.json`. Only a printer whose used offset differed SHALL get a reset to acknowledge. Until then prints SHALL refuse to start, and Valve Oil UI, the VO screen, and Fluidd SHALL show a dialog only acknowledging closes. Later runs SHALL leave the offset alone.

#### Scenario: Changed offset
- **WHEN** the offset Klipper uses isn't the stock value, which is the section's option, or the block's when SAVE_CONFIG commented out the section's line
- **THEN** the section holds the stock value, the block's copy is gone, and the record holds the old and stock values unacknowledged
- **AND** every dialog says what changed and to set the Z offset only with the print Z offset
- **AND** a print start fails with a message naming `VO_PROBE_OFFSET_ACKNOWLEDGE` until someone acknowledges it in a dialog or with that command

#### Scenario: Stock offset saved by SAVE_CONFIG
- **WHEN** the section's line is commented out and the block holds the stock value
- **THEN** the section holds the stock value again, the block's copy is gone, and the record says nothing was reset
- **AND** no dialog shows and prints start as before

#### Scenario: Offset set after the check
- **WHEN** a later install or update runs on a printer with the record
- **THEN** printer.cfg's probe offset is left as the operator set it

### Requirement: Motion-free nozzle load-cell signal check
Valve Oil's configuration SHALL provide an operator-invoked load-cell response check with console prompts and an automatic signal assessment, without homing, movement, heating, calibration changes, or homing-safety certification.

#### Scenario: Operator checks the cold sensor response
- **WHEN** the printer is idle, all heater targets are off, the nozzle and bed are below 40 °C, the raw readout command is available, and the operator confirms nozzle access and bed clearance
- **THEN** Fluidd exposes a `CONFIRM` input that must be set to `1`
- **AND** the test prompts the operator to leave the nozzle untouched, get ready to press lightly upward without forcing it, and stop touching it after the pressure interval
- **AND** each preparation instruction repeats three times, one second apart, followed by a five-second wait before measurement
- **AND** each six-second measurement interval repeats `Measuring...` or `PRESS` three times, with sampling throughout the `PRESS` interval
- **AND** the console shows only the English prompts and result, not QIDI's raw readout lines
- **AND** a sustained pressure change must exceed baseline noise and the signal must settle near baseline after release to report `RESPONSE_DETECTED` with a plain-language message that the readings look correct
- **AND** an insufficient pressure change reports `INCONCLUSIVE`, while saturated, unsustained, or non-recovering readings report `NO_RELIABLE_RESPONSE`, with plain-language advice to investigate further and the measured reason
- **AND** up to two isolated outlier readings per interval do not change the result

#### Scenario: Unsafe or unsupported test is refused
- **WHEN** a print is active or paused, motion activity is reported, a heater target is nonzero, the nozzle or bed is too hot, clearance is unconfirmed, or the raw readout command is unavailable
- **THEN** the test stops before sampling and explains the unmet condition
- **AND** it does not substitute `QUERY_PROBE` or a motion-based probe command

#### Scenario: Conditions change or a read fails during sampling
- **WHEN** an admission condition becomes unsafe during the test, or a raw read still fails, is missing, malformed, or ambiguous after brief retries
- **THEN** the test stops sampling and reports `INCONCLUSIVE` without a stale successful result
- **AND** a failed raw read, including an empty sensor reply, does not shut down Klipper
- **AND** it does not alter the changed printer state
- **AND** concurrent test requests cannot replace the active measurements

#### Scenario: Signal response is not a homing certification
- **WHEN** the signal check ends
- **THEN** it explains that the homing-trigger path remains unverified, including after a detected response
- **AND** an unsuccessful check instructs the operator not to apply more force or home/probe until the cause is understood
- **AND** normal homing and print-start behavior remain unchanged

### Requirement: Non-blocking saved Z-offset diagnostics
Valve Oil's configuration SHALL report requests to save a numeric zero to `z_offset` in the Klipper console and log without blocking or changing the save.

#### Scenario: Zero offset save is requested
- **WHEN** `SAVE_VARIABLE` requests a numeric zero for `z_offset`, including when the saved offset is already zero
- **THEN** a warning identifies the request and records the previous saved offset, current runtime offset, print state and filename, available QIDI main/sub-status, captured offset and validity, and original command parameters
- **AND** unavailable optional status fields do not prevent the save

#### Scenario: Screen and Fluidd saves retain their behavior
- **WHEN** the touchscreen, Fluidd, or a macro saves a variable
- **THEN** the original save command receives the original parameters and quoting unchanged
- **AND** nonzero Z offsets and unrelated variables produce no zero-offset warning
- **AND** the original command retains responsibility for validation and save errors

### Requirement: Bed soak test
Valve Oil's configuration SHALL provide an operator-run bed soak test that sets up as print start does, measures one full-bed mesh with the bed and chamber heaters off, then heats the bed and, optionally, the chamber and measures further meshes until it ends. The nozzle SHALL stay at print start's probing temperature throughout, and Z tilt adjust SHALL run only during setup.

#### Scenario: Test runs to the end
- **WHEN** an operator starts the test while the printer is idle, giving a bed target, an optional chamber target, a mesh size, a time limit, whether to stop once the bed stops moving, and whether to keep heating afterwards
- **THEN** the nozzle heats to print start's probing temperature, and the printer homes, wipes the nozzle at the chute, runs Z tilt adjust, homes Z again, and measures one mesh, all before the bed and chamber heaters turn on
- **AND** the bed and chamber temperatures, the step the test is on, and each new mesh's results are available live while it runs
- **AND** with stopping enabled, the test ends once the bed has stopped moving and the chamber, if heated, has reached its wait temperature or stopped warming. Otherwise it ends at the time limit
- **AND** the run's settings, temperatures, meshes, and results are saved as a run file that stays after the test

#### Scenario: Test is refused
- **WHEN** a print is running or paused, a test is already running, a target is outside that heater's limits, or a chamber target is given on a printer without a chamber heater
- **THEN** nothing moves or heats, and the console says why

#### Scenario: Operator stops the test
- **WHEN** an operator stops the test
- **THEN** the heaters the test turned on turn off at once, unless the operator asked to keep heating, and the test ends no later than the end of the mesh being measured
- **AND** when it is stopped through Klipper's API, as Valve Oil UI's and Fluidd's **Stop** do, the probing in progress ends before its next probe sample, with the test reported as stopped
- **AND** the results so far are reported and saved

#### Scenario: Something else takes over the printer
- **WHEN** a print starts, or something other than the test changes the bed, chamber, or nozzle target, while the test runs
- **THEN** the test ends and says why
- **AND** a print keeps every heater as it is, and a changed target keeps that heater as it is, while the other heaters the test turned on turn off

#### Scenario: Homing or probing fails
- **WHEN** homing, Z tilt adjust, or a probe fails during the test
- **THEN** the test ends, its heaters turn off, and the console and the saved run say what failed

### Requirement: Bed soak results
The bed soak test SHALL report, counting from when the heaters turned on, when the bed reached print start's bed wait temperature, when the chamber reached print start's chamber wait temperature, when the bed stopped moving, and when the printer was ready to print, the later of the chamber and stopped-moving times. For each mesh it SHALL report the whole bed's height change since the first mesh, its shape change with that height change removed, and its speed of change since the previous mesh.

#### Scenario: Bed stops moving
- **WHEN** after the bed reaches its wait temperature, the bed's speed stays under the stopped-moving limit for three meshes in a row through the end of the test
- **THEN** the stopped-moving time is the first mesh of that stretch

#### Scenario: Bed starts moving again
- **WHEN** the bed's speed rises back over the stopped-moving limit after three meshes under it
- **THEN** the stopped-moving time is cleared and taken again from the next stretch under the limit

#### Scenario: Chamber can't reach its target
- **WHEN** the chamber stops warming before it reaches its wait temperature
- **THEN** the results name the highest chamber temperature reached instead of a chamber time, and the bed's times are still reported

### Requirement: Bed soak problem points
The bed soak test SHALL flag probe points and meshes whose readings can't be trusted, show them with the results, and keep them out of the reported bed movement.

#### Scenario: Point needs a retry
- **WHEN** a point's probe samples disagree and the probe retries
- **THEN** that point is flagged in that mesh with its number of tries and how far apart its samples were

#### Scenario: Point out of line with the bed
- **WHEN** a point's change between two meshes taken after the bed reached its wait temperature differs from the change of the points around it by more than the out-of-line limit
- **THEN** that point is flagged in that mesh, and it doesn't change the mesh's speed

#### Scenario: Probe readings jump
- **WHEN** after the bed reached its wait temperature, the check point at the bed centre, probed between meshes, moves during one mesh by more than the jump limit beyond the movement of the meshes before and after it
- **THEN** that mesh isn't used, heights after it are corrected by the size of the jump, and the results say when the jump happened and how large it was

#### Scenario: Bed heating unevenly
- **WHEN** the bed moves unevenly while it heats, before it reaches its wait temperature
- **THEN** no point is flagged out of line and no jump is found for those meshes

#### Scenario: Results with problems
- **WHEN** the test ends with a point flagged in more than one mesh, or after a jump
- **THEN** the results open with a warning that names the points and the jump and suggests checking the plate and running the test again

### Requirement: Probe retries stop at the configured limit
A probe point whose samples keep disagreeing SHALL be retried at most `samples_tolerance_retries` times and then fail with `Probe samples exceed samples_tolerance`, as upstream Klipper does. The load cell SHALL be re-zeroed for each retry after the nozzle has lifted off the bed. The fix SHALL apply only when QIDI's probe sampling code matches the vendor original it was written for, and SHALL be logged like the other Klipper fixes.

#### Scenario: Samples never agree
- **WHEN** a point's samples still disagree after `samples_tolerance_retries` retries, during any probe, mesh, or Z tilt adjust
- **THEN** the command fails with `Probe samples exceed samples_tolerance` instead of probing that point forever

#### Scenario: Samples agree after a retry
- **WHEN** a point's samples agree within that number of retries
- **THEN** each retry's samples are measured from the bed, not from where the nozzle lifted to, and probing carries on

#### Scenario: Changed vendor probe code
- **WHEN** QIDI's probe sampling code differs from the original the fix was written for
- **THEN** it is left unchanged and `klippy.log` says the fix was skipped

### Requirement: Problem points from any bed mesh
Valve Oil's configuration SHALL record, for every bed mesh measured, including print start's, the points whose probe samples disagreed and needed a retry, with each point's number of tries and sample spread. It SHALL publish them for the most recent mesh measured since Klipper started, without changing how the mesh is probed.

#### Scenario: Mesh with retried points
- **WHEN** a bed mesh is measured and a point needs a retry
- **THEN** the point, its tries, and its sample spread are available with the time the mesh was measured, until the next mesh is measured or Klipper restarts

#### Scenario: Fluidd shows them
- **WHEN** the package's Fluidd build is served and the loaded mesh is the most recent one measured
- **THEN** the Bed mesh card marks those points on the mesh and lists them, and Bed mesh controls shows how many there were

### Requirement: Bed soak leaves the printer as found
When the bed soak test ends for any reason, no saved mesh profile SHALL have been added, changed, or removed, the test SHALL have left no config save pending, and the mesh loaded before the test SHALL be loaded again. The nozzle heater SHALL be off. The bed and chamber heaters SHALL be off unless the operator asked to keep heating and the test reached its end normally. Print start, its waits, and its mesh SHALL be unchanged by the test and its results.

#### Scenario: Test ends
- **WHEN** a bed soak test ends after measuring meshes
- **THEN** the bed mesh profiles and pending config save state match what they were before the test, and the previously loaded mesh is loaded

### Requirement: Bed soak in Fluidd
The package's Fluidd build SHALL show a Bed soak card under Bed mesh on its Tune page when the bed soak module is present.

#### Scenario: Operator uses the card
- **WHEN** an operator opens the Tune page
- **THEN** the card starts and stops the test, follows it live, shows the results and problem points, and lists, opens, compares, and deletes saved runs

### Requirement: Pending configuration status reflects unsaved values

Valve Oil SHALL report pending configuration changes when current saveable values or deleted saved sections differ from confirmed persisted state, or an attempted save remains unconfirmed. With confirmed persistence, repeating or reverting an edit SHALL not leave a false pending indication. Save failure SHALL not acknowledge unsaved values.

#### Scenario: An edit repeats or returns to a saved value

- **WHEN** a configuration setter repeats a saved value, an edit returns to that value, or a newly added section is removed before saving
- **THEN** those operations leave no pending item unless other unsaved changes remain
- **AND** saved values outside the generated autosave block are also recognized

#### Scenario: A background or native save succeeds

- **WHEN** configuration values are written and flushed to storage and the persisted state is read back
- **THEN** the pending items reflect differences from that saved state
- **AND** with no newer differences the native pending flag is false for all UI consumers

#### Scenario: A saved value spans several lines

- **WHEN** a bed mesh profile's indented `points` are saved and read back with the indentation stripped
- **THEN** the saved profile is not pending

#### Scenario: A re-added section lacks a saved option

- **WHEN** a saved autosave section is removed and added again without one of its saved options
- **THEN** the section is pending, since saving would drop that option

#### Scenario: A native save without restart is confirmed

- **WHEN** QIDI's `SAVE_CONFIG_QD` has written printer.cfg
- **THEN** reading it back to confirm the save runs off Klipper's main loop, and later saves wait for it

#### Scenario: A native save is refused before writing

- **WHEN** a native save fails before printer.cfg changes, such as for an option that conflicts with an included file
- **THEN** persistence is not marked unconfirmed
- **AND** reverting the edit leaves nothing pending

#### Scenario: Edits arrive while a background save is running

- **WHEN** the worker saves one snapshot and newer values or section removals arrive before completion is reconciled
- **THEN** only the snapshot confirmed on disk becomes the saved baseline
- **AND** newer differences remain pending, including an edit back to a value from before the save
- **AND** a delayed older completion cannot replace a newer acknowledged save

#### Scenario: Saving or confirming persistence fails

- **WHEN** a write, storage flush or persisted-state read fails
- **THEN** the prior confirmed baseline remains authoritative and unsaved changes remain pending
- **AND** the error is reported rather than announcing a completed save
- **AND** reverting an edit after a failed write or flush does not claim that disk contents are unchanged; the pending indication remains until a save is confirmed

#### Scenario: A saved section is removed

- **WHEN** an operator removes a previously saved section
- **THEN** its removal remains pending until it is absent from the persisted configuration
- **AND** background saving supports removal of the final autosave section

### Requirement: Fault lines in klippy.log
Valve Oil's Klipper modules SHALL write one `vo_` line to `klippy.log` when a watched fault happens, naming what it affects and giving the numbers needed to judge it, and SHALL raise a printer warning only when the fault will fail the next operation and Valve Oil doesn't repair it first.

#### Scenario: A Box slot's step clock changes behind Klipper
- **WHEN** a Box's auto-feed leaves a slot's saved step clock different from the clock Klipper last left it with
- **THEN** `klippy.log` gets a line naming the slot and the offset in seconds, at the time it happens

#### Scenario: A fault Valve Oil repairs
- **WHEN** the watched fault is one Valve Oil repairs before it can fail an operation
- **THEN** it is logged and no printer warning is raised

#### Scenario: QIDI's code handles a watched reply
- **WHEN** QIDI's code handles a Box reply the watcher reads
- **THEN** QIDI's handler receives it as before, and the watcher neither receives it nor logs a fault from it

### Requirement: Closed-loop driver that doesn't answer
On a printer with QIDI's closed-loop X/Y motor drivers, Valve Oil's Klipper configuration SHALL say in `klippy.log` and the console, and as a printer warning until the driver answers, when a driver has reported no firmware version or reported itself not ready for 30 seconds. The Diagnostics check SHALL find the `klippy.log` line.

#### Scenario: Drivers answer after Klipper starts
- **WHEN** Klipper becomes ready and both drivers report their firmware version within a few seconds
- **THEN** nothing is said and no printer warning is raised

#### Scenario: A driver never answers
- **WHEN** the Y driver still reports no firmware version 30 seconds after Klipper is ready
- **THEN** `klippy.log` and the console get one line naming Y, and the printer warnings name Y until it answers
- **AND** once it answers, `klippy.log` and the console say so and the warning is gone

#### Scenario: A driver stops answering later
- **WHEN** a driver that answered reports itself not ready for 30 seconds
- **THEN** it is said the same way, counted from when it stopped answering

#### Scenario: A driver's firmware is being updated
- **WHEN** a driver reports no firmware version while its firmware update runs
- **THEN** nothing is said

### Requirement: Diagnostics check
Valve Oil UI SHALL offer a Diagnostics check that reads the printer's logs for every known fault signature within a bounded size and time, and lists each one found with what it means, what to do, and a docs link. It SHALL offer the result as a report to download. The same check SHALL run on a log file outside the printer.

#### Scenario: A signature is found
- **WHEN** an operator runs Diagnostics on a printer whose log shows a known fault
- **THEN** the screen names the fault in plain language with what to do and a link, and the report includes the log lines that showed it

#### Scenario: A fault the installed release fixes
- **WHEN** a log shows a fault from before the installed release, which fixes it
- **THEN** the check lists it as fixed by the installed release, apart from faults that need the operator

#### Scenario: Nothing is found
- **WHEN** no known signature appears in the logs checked
- **THEN** the screen says so and says how far back it looked

#### Scenario: A large log
- **WHEN** the log is larger than the check's budget
- **THEN** the check reads the newest part within the budget and says how far back it reached, and printing is not slowed

### Requirement: Z offset measured at print start
With `vo_measure_z_offset` on, a print with Valve Oil's start G-code SHALL measure its Z offset after the bed mesh and before the prime line. The printer SHALL draw a test line of the print's filament at the first layer's temperature, clear of the print and the prime line, measure it with the nozzle's load cell once the nozzle has cooled and been wiped, and print with the offset that puts the nozzle at the height the slicer asks for. It SHALL be off until the operator turns it on.

#### Scenario: Measured print
- **WHEN** a print starts with the setting on and the measurement succeeds
- **THEN** the first layer prints at the measured offset, with QIDI's nozzle-temperature compensation counted once on printers that have it
- **AND** the console says the offset used, and `klippy.log` holds every touch
- **AND** the prime line is drawn after the measurement

#### Scenario: Where the test line goes
- **WHEN** the plate has 15 mm of the mesh's area free in front of the first layer
- **THEN** the test line is drawn right in front of the prime line
- **AND** without that room it goes to the closest free spot around the print

#### Scenario: Any nozzle size
- **WHEN** the file was sliced for a 0.2, 0.4, 0.6, or 0.8 mm nozzle
- **THEN** the test line is drawn for that size and the measurement works the same way

#### Scenario: File sliced before the setting existed
- **WHEN** a file sliced earlier with Valve Oil's start G-code prints with the setting on
- **THEN** it is measured like any other

#### Scenario: Setting off or QIDI's start G-code
- **WHEN** the setting is off, or the file was sliced with QIDI's start G-code
- **THEN** no test line is drawn and the print uses the saved Z offset as before

### Requirement: An untrusted Z offset measurement is never used
A measurement that fails or can't be trusted SHALL leave the print on its saved Z offset and say why in the console. It SHALL NOT cancel or fail the print.

#### Scenario: Unreliable test line
- **WHEN** the line is missing, lifted, uneven, or too soft to measure, the plate reads differently afterwards, or the result is further from the saved offset than the limit
- **THEN** the measurement isn't used

#### Scenario: Measurement can't run
- **WHEN** the plate has no free spot for the test line, the file doesn't say which nozzle size it was sliced for or where its first layer is, or a probe or move in the measurement fails with a command error
- **THEN** the measurement isn't used, and the nozzle is clear of the plate before the next move

#### Scenario: Cancelled while measuring
- **WHEN** the operator cancels the print during the measurement
- **THEN** it stops before the next touch, the cancel runs as at any other point of the start, and the saved Z offset is unchanged

### Requirement: Print start pauses when the Z offset can't be measured
With `vo_measure_z_offset_pause` on, which it SHALL be until the operator turns it off, a print start whose measurement isn't used SHALL pause before the prime line, with the nozzle off and the bed at its temperature. With it off, the print SHALL go on with the saved Z offset.

#### Scenario: Resumed
- **WHEN** the operator resumes, from any client
- **THEN** the print goes on to the prime line with the saved Z offset, and any change the operator made to it during the pause

#### Scenario: Cancelled instead
- **WHEN** the operator cancels during the pause
- **THEN** the print ends, and a pause in the next print resumes as usual

#### Scenario: No filament
- **WHEN** the operator resumes with no filament at the toolhead
- **THEN** the print stays paused and the console says to load filament

#### Scenario: Pause turned off
- **WHEN** the measurement fails with the pause off
- **THEN** the print goes on without stopping, and the console says it uses the saved Z offset

### Requirement: Adjustments to a measured Z offset carry over
A Z offset adjustment the operator makes during a measured print SHALL be added to every later measured offset, and SHALL NOT change the saved Z offset that prints use without a measurement.

#### Scenario: Operator adjusts a measured print
- **WHEN** the operator raises the nozzle 0.02 mm during a measured print, and a later print is measured
- **THEN** the later print uses its own measured offset plus 0.02 mm

#### Scenario: Setting turned off again
- **WHEN** the operator turns the measurement off after adjusting measured prints
- **THEN** the next print uses the saved Z offset from before

### Requirement: Z offset measurement between prints
`VO_MEASURE_Z_OFFSET` SHALL run the same measurement while no print is running or paused, at the nozzle and bed temperatures given, and report the offset without applying or saving it. It SHALL turn the heaters off when it ends or fails.

#### Scenario: Measurement reported
- **WHEN** an operator runs the command on an idle printer with filament at the toolhead and a clear plate
- **THEN** the console shows the measured offset beside the saved one, or why the measurement can't be trusted

#### Scenario: Refused
- **WHEN** a print is running or paused, filament is drying on the bed, or no temperature is given
- **THEN** the command says so and nothing heats or moves

### Requirement: Z offset measurement setting in both UIs
Settings → Printer in Valve Oil UI and on the VO screen SHALL offer **Measure Z offset before each print** and **Pause if the Z offset can't be measured**, saved with the same commands, on printers whose Klipper has the measurement.

#### Scenario: Turned on from either UI
- **WHEN** an operator turns the setting on in one UI
- **THEN** the other shows it on, and it applies from the next print start
