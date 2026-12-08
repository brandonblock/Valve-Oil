# Spec Delta

## MODIFIED Requirements

### Requirement: Print options on the touchscreen
Before starting a file, the VO screen SHALL offer the same one-print choices as VO UI's print dialog, through the same Klipper command. While printing, Tune SHALL set the heater targets, speed, flow, Z offset, and the fans the printer has, stepping the heater targets by VO UI's 5° or 1° and the Z offset by VO UI's steps.

#### Scenario: Box slots or the external spool
- **WHEN** an operator starts a file from the VO screen with each filament matched to a Box slot or the external spool
- **THEN** the screen offers and saves each filament's source as VO UI's print dialog does, so an external spool choice lasts one print and leaves Use QIDI Box as it was, and shows VO UI's warning when the external spool is chosen with no filament detected at the toolhead, still allowing the start as VO UI does

#### Scenario: Mesh chosen for one print
- **WHEN** an operator picks a saved mesh on the VO screen and starts the print
- **THEN** the print uses that mesh and probes no other, and the next print started from VO UI or a slicer uses the printer's mesh setting
