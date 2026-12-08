# Spec Delta

## ADDED Requirements

### Requirement: A missing update folder is put back
When QIDI's firmware manifest is missing, an install, an uninstall, the USB installer, and the update check SHALL first put back QIDI's update folder for the firmware QIDI's system package says is installed, from Valve Oil's copy or else from the mirror release `installer/package.yaml` pins, each file matching its pin and owned by root. They SHALL then read the firmware as usual.

#### Scenario: The folder was emptied
- **WHEN** QIDI's update folder has no firmware manifest and QIDI's system package names a firmware the release lists
- **THEN** the folder holds QIDI's manifest and board images for that firmware before the run reads the firmware, and the run goes on as it would have with them
- **AND** the run's log says the folder was put back and where its files came from

#### Scenario: No network
- **WHEN** the folder is put back on a printer without a network and Valve Oil's copy matches the installed firmware
- **THEN** it comes back from the copy

#### Scenario: The folder can't be put back
- **WHEN** QIDI's system package names a firmware the release doesn't list, or no file source answers or matches its pin
- **THEN** nothing is written to QIDI's update folder
- **AND** the run stops or the check fails with a message that QIDI's update folder is empty and how to get QIDI's files back, naming the firmware QIDI's system package reports
- **AND** a dry run says what it would restore and writes nothing

#### Scenario: A manifest is present
- **WHEN** QIDI's update folder holds a firmware manifest
- **THEN** no run changes the folder's files for this reason, whatever the manifest names

### Requirement: Valve Oil keeps a copy of QIDI's update folder
An install SHALL keep a copy of QIDI's firmware manifest and board images for the installed firmware when every file matches a restore set's pins for that firmware, and SHALL replace an earlier copy for other firmware. Uninstall SHALL remove the copy.

#### Scenario: Install on an intact folder
- **WHEN** an install finishes on a printer whose update folder matches a restore set for its firmware
- **THEN** Valve Oil's copy holds that set

#### Scenario: Folder that doesn't match
- **WHEN** an install finds update-folder files that don't match any restore set for the firmware
- **THEN** the earlier copy is kept as it was if it is for the installed firmware, and removed otherwise

## MODIFIED Requirements

### Requirement: USB installs keep QIDI's update folder
A run started from a USB drive on a supported firmware SHALL leave QIDI's update folder holding QIDI's firmware manifest and board images for that firmware, whether the operator installs, quits, or the run fails.

#### Scenario: Operator quits a USB run
- **WHEN** an operator starts the USB installer on a supported firmware and quits without installing
- **THEN** QIDI's update folder holds QIDI's manifest and board images for the printer's firmware

#### Scenario: The installer doesn't start
- **WHEN** QIDI's app has installed the drive's package but the installer fails to start
- **THEN** QIDI's update folder was already restored before the start was attempted

#### Scenario: Firmware the drive has no files for
- **WHEN** the drive's package runs on a printer whose QIDI firmware the drive carries no files for, and Valve Oil's copy is for that firmware
- **THEN** QIDI's update folder is restored from the copy before the installer is started

#### Scenario: Firmware with no restore set
- **WHEN** the drive's package runs on a printer whose QIDI firmware neither the drive nor Valve Oil's copy has files for, and the installer can't put the folder back from the mirror either
- **THEN** the touchscreen says QIDI's update folder was emptied and how to get QIDI's files back, and nothing else changes
- **AND** it says the firmware isn't supported yet only when the drive's release doesn't list it
