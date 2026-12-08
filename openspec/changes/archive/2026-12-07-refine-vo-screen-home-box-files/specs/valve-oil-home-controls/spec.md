## ADDED Requirements

### Requirement: Box slot actions fit where the filament is
VO UI's Box card SHALL show a Box slot's Unload and Eject while its filament is at the toolhead, its Load and Eject while its filament is at the slot, Cut only for the filament at the toolhead, and none of them for an empty slot. With no Box, the external spool SHALL show Load or Unload as the toolhead's filament sensor reads, and both when the sensor reads nothing.

#### Scenario: Filament waiting at its slot
- **WHEN** an operator selects a slot whose filament is at the slot and not loaded
- **THEN** the card shows Load and Eject, and no Unload or Cut

#### Scenario: Filament at the toolhead
- **WHEN** an operator selects the slot whose filament is loaded to the toolhead
- **THEN** the card shows Unload, Eject, and Cut, and no Load

### Requirement: The external spool shows as not loaded away from the toolhead
VO UI's Box card and External spool card, and the VO screen's Box tab, SHALL show the external spool as not loaded, with an empty spool and its saved filament dimmed, while the printer reports that the external spool's filament isn't at the toolhead. They SHALL show it as before while it is loaded, and while the toolhead's filament sensor reads nothing.

#### Scenario: A Box slot is loaded
- **WHEN** a Box slot feeds the toolhead
- **THEN** the external spool reads not loaded, with an empty spool and its saved filament dimmed

#### Scenario: The external spool is loaded
- **WHEN** the external spool's filament is at the toolhead
- **THEN** it shows its filament's color and name as loaded
