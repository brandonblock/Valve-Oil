## ADDED Requirements

### Requirement: QIDI's config save without restart doesn't block Klipper
QIDI's `SAVE_CONFIG_QD`, which QIDI's calibration macros and touchscreen use, SHALL write `printer.cfg` with QIDI's own checks, file contents, errors, and system-wide `sync`, without holding Klipper's main loop while it reads, parses, writes, and syncs. The command SHALL finish only once the file is written and on storage, and an error SHALL stop the command and the macro that ran it, as before.

#### Scenario: QIDI calibration saves a value
- **WHEN** a QIDI calibration macro runs `SAVE_CONFIG_QD` with a pending value
- **THEN** Klipper's timers and heater checks keep running while it saves, and the next command runs once `printer.cfg` holds the value and is on storage

#### Scenario: Save refused
- **WHEN** `SAVE_CONFIG_QD` runs with a pending value that an included file also sets
- **THEN** it stops with QIDI's error and `printer.cfg` is unchanged

## MODIFIED Requirements

### Requirement: RS-485 report keeps Klipper's main loop free
Keeping the RS-485 report current, and writing it for `VO_RS_BOX_REPORT`, SHALL hold Klipper's main loop only to read the printer's state. Hashing QIDI's modules, reading the kernel log, and writing the report SHALL happen outside it, and the hashes and kernel log SHALL be read again only when the modules or the USB serial devices change.

#### Scenario: Report rewritten while recording
- **WHEN** RS-485 hardware is being recorded and the report is due
- **THEN** Klipper's main loop reads the printer's state and moves on, and the report file is written without holding it

#### Scenario: Report asked for
- **WHEN** `VO_RS_BOX_REPORT` runs, while printing or not
- **THEN** it reads the kernel log again and writes the report outside Klipper's main loop, and answers once the report is written
- **AND** the report at shutdown reads the kernel log again and is written before Klipper goes on
