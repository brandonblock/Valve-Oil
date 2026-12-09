# printer-diagnostics Specification

## Purpose

Valve Oil's printer diagnostics catch faults QIDI's code causes behind Klipper's back: its Klipper modules log each watched fault the moment it happens, and Valve Oil UI's Diagnostics check finds every known fault signature in the printer's logs and explains it.

## Requirements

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
