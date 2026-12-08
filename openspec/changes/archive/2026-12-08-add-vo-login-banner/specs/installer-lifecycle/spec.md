## ADDED Requirements

### Requirement: Valve Oil's login message
An install SHALL show Valve Oil's header in the printer's SSH and console login message in place of QIDI's, without editing QIDI's files, and uninstall SHALL bring QIDI's back.

#### Scenario: Logging in after an install
- **WHEN** someone logs in to a printer with Valve Oil installed
- **THEN** the message shows the Valve Oil logo, within 80 columns, in place of QIDI's banner and warning
- **AND** under it the installed release, the printer, its QIDI firmware, the Klipper running, and the addresses of Valve Oil UI and Fluidd, each left out when the file it comes from can't be read
- **AND** the system figures QIDI's other login scripts print follow it unchanged

#### Scenario: An operator's own setting
- **WHEN** the setting file that switches QIDI's header off exists and Valve Oil didn't write it
- **THEN** the install keeps it as it is, and adds only Valve Oil's header

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled, whether or not the operator undoes the OS optimizations
- **THEN** the files Valve Oil wrote are removed, so QIDI's header shows again, and a setting file Valve Oil didn't write is left as it is
