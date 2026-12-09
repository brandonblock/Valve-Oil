# Spec Delta

## ADDED Requirements

### Requirement: Host records follow Valve Oil's own files
An install, update, or automatic-update check SHALL take a host file whose record holds a different hash back as Valve Oil's only when the file is byte for byte what a Valve Oil build wrote at that path over the original the record keeps, and SHALL otherwise preserve and report it as modified by the operator.

#### Scenario: A record left by a restore is repaired
- **WHEN** the installed state records an earlier build's hash for a host file Valve Oil changed, and the file is exactly what the installing build, a release or dev build from 26.11.22.3 up to the merge of #610, or the record copy kept in `printer_data` says Valve Oil wrote there over the same original
- **THEN** the run records the file as Valve Oil's, replaces it with its own build's file as for an unchanged one, and keeps the record of what was there before Valve Oil
- **AND** it prints one line per repaired file naming it, and a dry run says which records it would repair
- **AND** the next run finds nothing to repair, and uninstall puts back QIDI's originals and removes Valve Oil's files

#### Scenario: A file the operator changed stays theirs
- **WHEN** such a file matches no Valve Oil build
- **THEN** the run leaves it and its record as they are and reports it as modified after install and preserved
- **AND** uninstall leaves it in place
