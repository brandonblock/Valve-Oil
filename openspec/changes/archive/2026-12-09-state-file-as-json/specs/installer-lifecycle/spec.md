# Spec Delta

## ADDED Requirements

### Requirement: The installed state is JSON that earlier releases still read
Valve Oil SHALL record its installed state as JSON in the file `installer/package.yaml` `state.record_file` names, `config/vo_state.json`, and SHALL write the same text to `config/vo_state.yaml` before it. That text SHALL read back as the same state through the YAML parser of every release from 26.11.11.2 on. `config/vo_state.yaml` SHALL decide whether there is an installed state and which state counts. Uninstall SHALL remove both files.

#### Scenario: An update from an earlier release
- **WHEN** an install runs over a state an earlier release wrote, in YAML in `config/vo_state.yaml` only
- **THEN** it reads that state, and leaves the same JSON text in both files
- **AND** an earlier release's install, uninstall, restore, and update check read either file as the same state

#### Scenario: A failed update leaves the earlier release's state
- **WHEN** an install over an earlier release's state fails and puts its configuration back
- **THEN** `config/vo_state.yaml` is as that release wrote it and there is no `config/vo_state.json`

#### Scenario: The two files differ
- **WHEN** `config/vo_state.yaml` differs from `config/vo_state.json`, as after an earlier release wrote it following a downgrade, or a run that stopped between the two writes
- **THEN** the state in `config/vo_state.yaml` counts, in the printer, its backups, and its snapshots, and the next write puts it in both files
- **AND** when `config/vo_state.yaml` instead holds a later release's pointer naming `config/vo_state.json`, the record counts, and without the record the state is refused as unreadable

#### Scenario: Only the record is left
- **WHEN** `config/vo_state.json` is there without `config/vo_state.yaml`, as an earlier release's uninstall leaves it
- **THEN** there is no installed state, and the next install or uninstall removes the record

#### Scenario: A state earlier releases would read differently
- **WHEN** a state holds a fractional number, or a key longer than earlier releases' parser reads
- **THEN** writing it fails before either file changes, and characters that parser refuses or changes are written as escapes
- **AND** `scripts/check_release_manifest_loads.py` fails when a published release's own code reads a state this release writes differently, by the name the new package description gives or, from 26.11.22.3 on, by its own

### Requirement: A run reads the installed state once and writes it only when it changes
An installer run, including the hourly update check, SHALL parse the installed state at most once while neither of its files changes, and SHALL NOT write either file, or the copy of the system ledger kept beside the config folder, when what it would write is already there.

#### Scenario: The hourly check on an idle printer
- **WHEN** the update check runs, and on an enrolled idle printer whose release is current goes on to reconcile the system changes, which change nothing
- **THEN** it parses the installed state once, and neither state file nor the ledger's copy is written
