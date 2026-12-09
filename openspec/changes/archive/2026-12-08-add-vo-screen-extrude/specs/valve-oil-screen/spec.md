## ADDED Requirements

### Requirement: Extruding and retracting on the touchscreen
Control's Move tab SHALL offer VO UI's Extrude section: the nozzle's temperature, Retract, VO UI's lengths, Extrude, and the speed. Retract and Extrude SHALL send VO UI's extrude command for the chosen length and speed, and SHALL be disabled while a print runs, while Klipper reports the extruder can't extrude, and while the speed isn't above zero. They SHALL offer no tool and SHALL run the extruder whatever feeds the nozzle.

#### Scenario: Extrude with a hot nozzle
- **WHEN** the nozzle is hot enough to extrude, no print is running, and an operator chooses 25 mm and touches Extrude
- **THEN** the printer gets the same command as from VO UI's Extrude with 25 mm at the same speed, and pushes 25 mm through the nozzle

#### Scenario: Cold nozzle
- **WHEN** Klipper reports the extruder can't extrude
- **THEN** Retract and Extrude are disabled, and the column says to heat the nozzle to the printer's minimum extrude temperature, as VO UI does

#### Scenario: Paused print
- **WHEN** a print is paused with the nozzle hot and an operator touches Extrude
- **THEN** the filament is pushed through as between prints, as from VO UI

#### Scenario: Box slot or external spool loaded
- **WHEN** a Box slot's filament or the external spool's filament is at the toolhead, or nothing is, and an operator touches Retract or Extrude
- **THEN** the extruder runs the chosen length, and the VO screen asks for no tool and sends no Box command
