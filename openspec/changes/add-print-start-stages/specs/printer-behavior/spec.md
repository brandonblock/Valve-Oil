## ADDED Requirements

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

### Requirement: Print start stages end with the start
The reported stages SHALL clear when the start ends, is cancelled, or fails, and SHALL stay through a pause during the start, all without new start G-code.

#### Scenario: Start ends
- **WHEN** the prime line's retract runs, or the start G-code sets the print going without a pause during the start
- **THEN** no stage is reported afterwards

#### Scenario: Start stops
- **WHEN** the start is cancelled or a command in it fails
- **THEN** no stage is reported afterwards

#### Scenario: Pause during the start
- **WHEN** the start pauses, such as for a Box load that fails, and resumes
- **THEN** the stages stay until the prime line's retract, or the print's first layer with start G-code that has no retract

### Requirement: QIDI's start sub status gets values it takes
During a print start Valve Oil SHALL NOT pass QIDI's `print_stats_manager` a sub status its start list refuses. A refused value SHALL become QIDI's value for the same step where one exists, and SHALL be left out where none does. Outside a start, sub statuses SHALL reach QIDI unchanged.

#### Scenario: Homing and heating during a start
- **WHEN** a print start homes, waits for the bed or chamber, waits for the nozzle, or meshes
- **THEN** QIDI's sub status is its own value for that step or stays as it was, and the console has no `not valid for main status` line

#### Scenario: Homing outside a print
- **WHEN** the printer homes outside a print
- **THEN** QIDI's sub status is `homing`, as before
