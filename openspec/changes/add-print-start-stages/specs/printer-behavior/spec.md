## ADDED Requirements

### Requirement: Print start reports its stages
Valve Oil's print start SHALL report, while it runs, every stage of that start in the order it runs them and the current one, as status any client can read, whichever UI started the print. A planned stage the start doesn't run SHALL leave the list. Reporting SHALL NOT wait, move, or copy another object's status. `openspec/contracts/gcode-paths/` holds where each start path reports its stages.

#### Scenario: Box print start
- **WHEN** a print starts on a Box slot on a Max 4 or Plus 5 without staggered heating
- **THEN** the stages are homing, loading filament, cleaning the nozzle, heating the bed, leveling, homing Z, the bed mesh, heating the nozzle, and the prime line, each current while it runs
- **AND** heating stages carry their targets, loading the Box slot, and the bed mesh the saved mesh it uses or that it is adaptive

#### Scenario: Staggered heating with a chamber
- **WHEN** staggered heating is on and the print has bed and chamber targets
- **THEN** heating the bed and heating the chamber come before homing and don't appear again later

#### Scenario: Printer without leveling
- **WHEN** a print starts on a Smart 5
- **THEN** the stages have no leveling or Z home

### Requirement: Print start stages end with the start
The reported stages SHALL clear when the start ends, is cancelled, or fails, and SHALL stay through a pause during the start.

#### Scenario: Start stops
- **WHEN** the start is cancelled or a command in it fails
- **THEN** no stage is reported afterwards

#### Scenario: Pause during the start
- **WHEN** the start pauses, such as for a Box load that fails, and resumes
- **THEN** the stages stay, and clear when the start G-code reports the start's end

#### Scenario: Start G-code from before the prime line report
- **WHEN** a file sliced with start G-code that doesn't report the prime line starts
- **THEN** heating the nozzle stays current until the print begins, and the stages clear then
