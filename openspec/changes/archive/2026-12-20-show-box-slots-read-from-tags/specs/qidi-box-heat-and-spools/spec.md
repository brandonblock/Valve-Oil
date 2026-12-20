## ADDED Requirements

### Requirement: Slots read from a tag
On a USB Box with the Valve Oil Box firmware, a slot read that QIDI accepts a tag from SHALL list the slot in `vo_box_rfid` `slot_tags` with the tag's format, kept across restarts, until a read of the slot accepts no tag or the slot's inlet sensor shows its filament gone. Valve Oil UI and the VO screen SHALL each show a chip on the slot's tile and beside its filament, and name the format in the slot's details.

#### Scenario: Tagged spool read
- **WHEN** QIDI's read of a slot accepts the filament on its spool's tag
- **THEN** both screens show the chip on that slot

#### Scenario: Chip ends
- **WHEN** a read of the slot accepts no tag, or the slot's filament leaves its inlet
- **THEN** the chip goes

#### Scenario: Spool read on an empty slot's rollers
- **WHEN** a read accepts the tag of a spool whose filament isn't fed into the slot, and Klipper restarts
- **THEN** the chip stays until filament fed into the slot leaves it
