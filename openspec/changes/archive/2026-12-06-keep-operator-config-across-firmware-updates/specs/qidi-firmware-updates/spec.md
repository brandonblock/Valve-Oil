# Spec Delta

## ADDED Requirements

### Requirement: A firmware update keeps the operator's config changes
A firmware update SHALL put back what the operator changed in `printer_data/config` that QIDI's package deleted or replaced. It SHALL judge the change against QIDI's stock config for the firmware being replaced, and SHALL never carry as the operator's a value, line, or deletion that Valve Oil made. It SHALL finish this before the saved calibration is restored.

#### Scenario: The operator's own files
- **WHEN** a firmware update installs QIDI's package, and the config folder held regular files that QIDI's stock config for the replaced firmware doesn't have, such as the operator's macros, Shake&Tune's results, or Valve Oil's bed soak and Shake&Tune results
- **THEN** each is back at its path with its contents
- **AND** files the package keeps, Valve Oil's own files, and files Klipper, Moonraker, or QIDI's software regenerate are left as the update leaves them

#### Scenario: Sections and options the operator added or changed
- **WHEN** the operator had added a section, such as `[skew_correction]` or `[shaketune]` in `printer.cfg` or `[spoolman]` in `moonraker.conf`, or had added or changed an option in one of QIDI's Klipper or Moonraker config files, compared with QIDI's stock file for the replaced firmware
- **THEN** after the update, the new firmware's file has the added section whole and the operator's value for each such option, including where QIDI's new stock file ships a different value
- **AND** everything else in the file is QIDI's new stock content
- **AND** the saved calibration restore that follows treats a section brought back this way as present in the new firmware's config, so its saved profiles, such as `skew_correction <name>`, are carried too

#### Scenario: Valve Oil's own changes are not the operator's
- **WHEN** a value in the replaced file is one Valve Oil's install set for that option, a line is one Valve Oil's install adds, or a section is missing because Valve Oil's install deleted it
- **THEN** it is not carried, and the install for the new firmware applies Valve Oil's changes as it would to QIDI's stock file
- **AND** an option the operator changed to a value Valve Oil doesn't set stays the operator's after that install

#### Scenario: Changes that are not carried
- **WHEN** the operator had removed a section or option from QIDI's stock config, had changed a section the new firmware's file no longer has, had edited a QIDI file that isn't Klipper or Moonraker config, or no stock config exists for the replaced firmware
- **THEN** that change is not applied, the update doesn't fail because of it, and the result names each one with the path of the config backup
- **AND** the result lists what was carried back

#### Scenario: A resumed update
- **WHEN** a firmware update resumes after a power loss or a failed attempt at installing QIDI's package
- **THEN** it carries back the config from the backup taken before QIDI's package first ran, never files QIDI's package installed
