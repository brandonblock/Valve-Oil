# Spec Delta

## ADDED Requirements

### Requirement: The installed state's YAML copy names the record
Once a write by this release doesn't need to serve a release before 26.12.06.1, `config/vo_state.yaml` SHALL hold only a stub naming `config/vo_state.json`, with a schema version those releases refuse. A run started by such a release's update check or firmware update SHALL keep the full copy, which that release reads after the run. Readers SHALL keep taking a full copy where one is found. The stub SHALL stay as long as Valve Oil is installed.

#### Scenario: Earlier releases refuse the stub
- **WHEN** a release before 26.12.06.1 runs its install or uninstall by hand on a printer whose copy is the stub
- **THEN** it refuses the installed state before it changes anything, as it refuses any state it can't validate, and leaves both files

#### Scenario: An earlier release's update check installs this release
- **WHEN** an update check or firmware update of a release before 26.12.06.1 starts this release's install
- **THEN** the install leaves the same full state in both files, and that release reads it as installed when the install ends
- **AND** the next write by this release replaces the copy with the stub

#### Scenario: Releases that read the stub
- **WHEN** a release from 26.12.06.1 on reads a printer whose copy is the stub, after a downgrade or from a backup
- **THEN** it reads the record, and a stub without its record is refused as unreadable

#### Scenario: A write stopped part way
- **WHEN** a write that replaces a full copy with the stub, or an uninstall, stops part way
- **THEN** the state that counts is the one from before the write, or one the next uninstall can finish from
