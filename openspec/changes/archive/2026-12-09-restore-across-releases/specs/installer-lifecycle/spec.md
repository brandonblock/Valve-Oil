# Spec Delta

## ADDED Requirements

### Requirement: A restore leaves one release
`restore.sh` SHALL leave the configuration, Valve Oil's Klipper and the Valve Oil modules in QIDI's Klipper, and the host files on one Valve Oil release, with an installed state whose record of host changes describes the host files that are there.

#### Scenario: Restoring a backup an update made
- **WHEN** a restore on a printer with Valve Oil installed puts back a backup whose installed state records a different Valve Oil version, macro tree, patch set, or Klipper source than the installed state it replaces, or the installed state is gone
- **THEN** after putting the backup back and verifying it, the restore installs the installed release over it, as an update would, so Klipper starts with it
- **AND** the operator's own files and settings are as the backup holds them
- **AND** an install that doesn't finish leaves the restored configuration, and the restore says to run `./install.sh`

#### Scenario: Restoring a backup of the installed release
- **WHEN** the backup's installed state records the same version, macro tree, patches, and Klipper source as the installed state it replaces
- **THEN** the backup is put back as it is, with no install after it

#### Scenario: The host record stays
- **WHEN** a restore puts back a backup holding an installed state, on a printer with an installed state or a kept copy of its host record
- **THEN** the restored installed state holds that record of the host's Valve Oil changes in place of the backup's
- **AND** the next install replaces and records the host files as it would without the restore, and none is reported as modified after install

#### Scenario: Finishing a recovery
- **WHEN** a restore runs with the recovery sentinel present
- **THEN** it puts the backup back exactly, with no install after it, so the sentinel can be cleared against it

#### Scenario: Restoring without Valve Oil installed
- **WHEN** a restore runs on a printer without Valve Oil installed, as after an uninstall
- **THEN** it puts the backup back as it is, with no install after it
