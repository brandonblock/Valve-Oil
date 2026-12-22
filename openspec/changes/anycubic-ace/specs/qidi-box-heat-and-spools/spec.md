# Spec Delta

## MODIFIED Requirements

### Requirement: QIDI RS-485 device evidence
Valve Oil's configuration SHALL detect QIDI RS-485 Boxes, buffers, and racks without changing how QIDI's code talks to them. Once detected, it SHALL record RS-485 frames in both directions, QIDI's RS-485 log lines, and status changes outside `klippy.log`, keep a shareable report current, and ask once per Klipper start for an issue. Chip ids and USB serial numbers SHALL be salted hashes. `VO_RS_BOX_REPORT` SHALL write the report on demand.

#### Scenario: Printer without RS-485 hardware
- **WHEN** no RS-485 adapter, device, or non-Klipper USB serial adapter other than an Anycubic ACE is present
- **THEN** no RS-485 log, report, or salt file is written unless `VO_RS_BOX_REPORT` runs
- **AND** QIDI's code retries its missing adapter every 30 s instead of every 2 s, and detection runs every minute instead of every 10 s, until RS-485 hardware is seen

#### Scenario: RS-485 hardware is attached
- **WHEN** QIDI's RS-485 code opens its adapter, an RS-485 device registers or sends traffic, or a non-Klipper USB serial adapter other than an Anycubic ACE appears
- **THEN** every frame in both directions is recorded with its time, address, command, and payload, identical repeats are counted rather than repeated, and the console asks once for an issue with the report and log

#### Scenario: Only saved RS-485 Box ids or leases
- **WHEN** saved variables hold RS-485 Box ids or address leases and nothing else points to RS-485 hardware
- **THEN** nothing is recorded and the console asks for nothing, and a report written by `VO_RS_BOX_REPORT` lists them with the ids as salted hashes

#### Scenario: An Anycubic ACE is attached
- **WHEN** an ACE Pro, or an adapter of the kind the ACE 2 Pro's cable has, is attached with **Anycubic ACE** on
- **THEN** nothing is recorded for it and the console asks for no RS-485 issue
