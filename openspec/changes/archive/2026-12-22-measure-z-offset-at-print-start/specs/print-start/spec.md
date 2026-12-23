## MODIFIED Requirements

### Requirement: Print start reports its stages
Valve Oil's print start SHALL report, while it runs, every stage of that start in the order it runs them and the current one, as status any client can read, whichever UI started the print, with the start G-code Valve Oil has shipped and without new start G-code. A planned stage the start doesn't run SHALL leave the list. Reporting SHALL NOT wait, move, or copy another object's status. `openspec/contracts/gcode-paths/` holds where each start path reports its stages.

#### Scenario: Box print start
- **WHEN** a print starts on a Box slot on a Max 4 or Plus 5 without staggered heating
- **THEN** the stages are homing, loading filament, cleaning the nozzle, heating the bed, leveling, homing Z, the bed mesh, and heating the nozzle with the prime line, each current while it runs
- **AND** heating stages carry their targets, the last stage the first layer's temperature, loading the Box slot, and the bed mesh the saved mesh it uses or that it is adaptive

#### Scenario: Staggered heating with a chamber
- **WHEN** staggered heating is on and the print has bed and chamber targets
- **THEN** heating the bed and heating the chamber come before homing and don't appear again later

#### Scenario: Printer without leveling
- **WHEN** a print starts on a Smart 5
- **THEN** the stages have no leveling or Z home

#### Scenario: Start that measures the Z offset
- **WHEN** a print starts with Z offset measurement on
- **THEN** measuring the Z offset is a stage between the bed mesh and heating the nozzle with the prime line
- **AND** a start that skips the measurement drops the stage
