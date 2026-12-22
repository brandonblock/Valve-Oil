# Spec Delta

## MODIFIED Requirements

### Requirement: Files, folders, and the USB drive on the touchscreen
The VO screen's Files SHALL list the gcodes root's files, its folders, the USB drive's contents, and the network share's contents each on its own tab, SHALL offer the USB tab only while a drive is in and the Share tab only while a share is set up and can be used, and SHALL return from a folder to the folder above it.

#### Scenario: Drive removed
- **WHEN** no USB drive is in the printer
- **THEN** Files offers no USB tab

#### Scenario: The share's server is off
- **WHEN** an operator opens the Share tab while its server is off
- **THEN** the tab says the server doesn't answer and offers to try again, and the other tabs work meanwhile
