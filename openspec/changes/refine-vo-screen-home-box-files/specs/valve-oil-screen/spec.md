## MODIFIED Requirements

### Requirement: QIDI Box slots on the touchscreen
The VO screen SHALL show each QIDI Box slot's filament, color, and state as VO UI shows them, and SHALL let an operator set a slot's filament, write it to the spool's tag, and load, unload, or eject a slot. It SHALL show only the slot actions VO UI's Box card shows for where the slot's filament is. The materials and brands it offers SHALL be the lists edited in VO UI.

#### Scenario: Slot changed on the touchscreen
- **WHEN** an operator sets a slot's filament from the VO screen
- **THEN** VO UI shows the same filament for that slot

#### Scenario: Tag written on the touchscreen
- **WHEN** an operator writes a slot's spool tag from the VO screen
- **THEN** the slot is set to the filament and color written, the printer gets the command VO UI sends for the write, and the VO screen shows how the write ended in VO UI's words

## ADDED Requirements

### Requirement: Preheat on the touchscreen
Between prints, the VO screen SHALL offer a preheat that starts from any of VO UI's temperature presets and lets the operator change each heater's target and the auxiliary fan's speed before heating, for the heaters and fans the printer has. A preset heated unchanged SHALL send the same commands as applying it from VO UI.

#### Scenario: Preset changed before heating
- **WHEN** an operator picks a preset, raises the nozzle's target, and heats
- **THEN** the printer heats to the preset's targets with the raised nozzle target

#### Scenario: Heaters already on
- **WHEN** any heater has a target between prints
- **THEN** Home offers Cool down in place of Preheat

### Requirement: Files, folders, and the USB drive on the touchscreen
The VO screen's Files SHALL list the gcodes root's files, its folders, and the USB drive's contents each on its own tab, SHALL offer the USB tab only while a drive is in, and SHALL return from a folder to the folder above it.

#### Scenario: Drive removed
- **WHEN** no USB drive is in the printer
- **THEN** Files offers no USB tab
