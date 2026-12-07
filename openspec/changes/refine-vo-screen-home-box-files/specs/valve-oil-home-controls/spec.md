## ADDED Requirements

### Requirement: Box slot actions fit where the filament is
VO UI's Box card SHALL show a Box slot's Unload and Eject while its filament is at the toolhead, its Load and Eject while its filament is at the slot, Cut only for the filament at the toolhead, and none of them for an empty slot. With no Box, the external spool SHALL show Load or Unload as the toolhead's filament sensor reads, and both when the sensor reads nothing.

#### Scenario: Filament waiting at its slot
- **WHEN** an operator selects a slot whose filament is at the slot and not loaded
- **THEN** the card shows Load and Eject, and no Unload or Cut

#### Scenario: Filament at the toolhead
- **WHEN** an operator selects the slot whose filament is loaded to the toolhead
- **THEN** the card shows Unload, Eject, and Cut, and no Load
