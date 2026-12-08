# Spec Delta

## ADDED Requirements

### Requirement: Print start uses external spool filament found at the toolhead
With a USB Box attached and Use QIDI Box on, when print start finds filament at the toolhead filament sensor while the Box hub sensor reads clear, Valve Oil's configuration SHALL treat that filament as the external spool's. It SHALL do so before any Box motion, whatever the start tool's mapping. A print that uses one filament SHALL print it from the external spool, and a print that uses several SHALL pause and ask.

#### Scenario: One filament prints from the external spool
- **WHEN** a print that uses one filament starts in that state
- **THEN** print start turns the Box off for this print, prepares the external spool without loading a Box slot, and the console says the toolhead holds the external spool's filament and the print uses it
- **AND** normal slicer end G-code turns the Box back on, as after a start tool on no connected Box

#### Scenario: Several filaments pause for the operator
- **WHEN** a print that uses several filaments, or a print whose start G-code doesn't say how many it uses, starts in that state
- **THEN** print start pauses the print before any Box motion, and the console says the toolhead holds the external spool's filament and asks to print every filament from it or cancel
- **AND** VO UI and the VO screen show that question with Print from the external spool and Cancel print

#### Scenario: The operator answers
- **WHEN** the operator picks Print from the external spool, or resumes the paused start from any client
- **THEN** print start turns the Box off for this print and continues from the external spool, and every later filament change keeps to it
- **AND** when the operator picks Cancel print, the print is cancelled with no Box motion

#### Scenario: Filament through the hub or an empty toolhead
- **WHEN** the hub sensor detects filament or reports nothing, the toolhead sensor detects nothing, Use QIDI Box is off, no Box is attached, or the Box adapter is not the USB adapter
- **THEN** print start prepares filament as it did before

### Requirement: Filament source chosen for one print
VO UI's print dialog SHALL offer each Box slot that suits a filament and the external spool as that filament's source, for the print it starts. With Use QIDI Box on, choosing the external spool for any filament SHALL choose it for every filament, and the print SHALL run from the external spool with the Box back on at its end. With Use QIDI Box off, the dialog SHALL show every filament on the external spool and say the Box is off.

#### Scenario: External spool chosen with the Box on
- **WHEN** an operator chooses the external spool for a filament and starts the print
- **THEN** every filament in the dialog shows the external spool, print start prints from the external spool without loading a Box slot, and Use QIDI Box is on again after the print ends normally

#### Scenario: Box slots chosen
- **WHEN** an operator chooses a Box slot for every filament and starts the print
- **THEN** each tool's slot is saved before the print starts and Use QIDI Box is unchanged

#### Scenario: Use QIDI Box is off
- **WHEN** the print dialog opens with Use QIDI Box off and a Box attached
- **THEN** every filament shows the external spool, the dialog says the Box is off and where to turn it on, and starting the print saves no tool's slot and leaves Use QIDI Box off
