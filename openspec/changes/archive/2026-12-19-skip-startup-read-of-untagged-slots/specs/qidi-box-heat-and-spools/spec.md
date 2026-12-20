## ADDED Requirements

### Requirement: Start-up tag read leaves out untagged slots
On a USB Box with the Valve Oil Box firmware, QIDI's start-up tag read SHALL leave out each slot whose last two reads found no tag while filament was at its inlet and whose inlet sensor hasn't changed since, with a console line naming the slots. A read of the slot that QIDI takes a tag from, or a change of its inlet sensor while Klipper runs, SHALL return it to the start-up read, and the slot's own read SHALL stay unchanged.

#### Scenario: Slot read no tag
- **WHEN** Klipper starts and a slot whose last two reads found no tag still has its filament at the inlet
- **THEN** QIDI's start-up read neither feeds nor reads that slot
- **AND** the console names the slot and says to read its tag from the slot after a spool change with the printer off

#### Scenario: Spool changed while Klipper runs
- **WHEN** the slot's inlet sensor changes while Klipper runs
- **THEN** the next start-up read reads the slot

#### Scenario: One tagless read
- **WHEN** a slot's last read found no tag and the one before it named a tag, or there was none
- **THEN** the next start-up read reads the slot

#### Scenario: Box on QIDI's firmware
- **WHEN** a slot's Box no longer runs the Valve Oil Box firmware
- **THEN** the start-up read reads the slot, as QIDI's does

#### Scenario: Tagged slot
- **WHEN** a slot's last read named a tag
- **THEN** the start-up read reads it at every start, as QIDI's does

#### Scenario: Read from the slot
- **WHEN** the operator reads a left-out slot's tag
- **THEN** the read feeds and reads the slot as before, and a tag it names returns the slot to the start-up read
