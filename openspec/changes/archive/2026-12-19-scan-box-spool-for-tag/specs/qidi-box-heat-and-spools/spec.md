## ADDED Requirements

### Requirement: Box tag scan
On a USB Box with the Valve Oil Box firmware, `VO_BOX_RFID_SCAN SLOT=` SHALL turn the spool on a slot QIDI counts empty, with no filament at its inlet, backward up to 700 mm, polling the slot's reader every 10 mm, stop when a tag comes past, and run QIDI's own slot read on it. A tag at the reader before the turn SHALL count only after 200 mm without it. The scan MUST NOT turn a slot with filament, or start a read while QIDI reads on the reader.

#### Scenario: Tag comes past
- **WHEN** the operator scans an empty slot whose spool's tag faces the reader
- **THEN** the spool stops with its tag at the reader, QIDI's read sets the slot's filament, and the console names it

#### Scenario: No tag in a full turn
- **WHEN** no tag comes past in 700 mm
- **THEN** the scan stops and the console says to turn the spool over or put a tag on the side facing the reader

#### Scenario: The other slot's tag at the reader
- **WHEN** the tag of the spool in the reader's other slot stays at the reader through the turn
- **THEN** the scan doesn't stop for it and sets nothing from it

#### Scenario: QIDI reads the other slot during the turn
- **WHEN** QIDI starts a read on the slot's reader while the spool turns, such as for filament put in the other slot
- **THEN** the spool stops, QIDI's read carries on, and the console says to scan again when it finishes

#### Scenario: Blank tag
- **WHEN** a tag comes past but QIDI's read accepts no filament from it
- **THEN** the console says so and points to `VO_BOX_RFID_WRITE` for the slot

#### Scenario: Slot with filament
- **WHEN** the operator scans a slot with filament at its inlet or loaded
- **THEN** nothing turns and the console says only a spool with no filament fed is turned
