## ADDED Requirements

### Requirement: Slots read from a tag
On a USB Box with the Valve Oil Box firmware, a slot read that QIDI accepts a tag from SHALL list the slot in `vo_box_rfid` `slot_tags` with the tag's format, kept across restarts, until a read of the slot accepts no tag or the slot's inlet sensor shows its filament gone. Valve Oil UI SHALL show a chip on the slot's tile and beside its filament, naming the format, and the VO screen SHALL show it on the slot's tile.

#### Scenario: Tagged spool read
- **WHEN** QIDI's read of a slot accepts the filament on its spool's tag
- **THEN** both screens show the chip on that slot

#### Scenario: Chip ends
- **WHEN** a read of the slot accepts no tag, or the slot's filament leaves its inlet
- **THEN** the chip goes
