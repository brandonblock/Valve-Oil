## ADDED Requirements

### Requirement: Blank spool tag question
On a USB Box with the Valve Oil Box firmware, a slot read that QIDI accepts no tag from, of a slot with filament at its inlet, during which exactly one blank tag was away from the reader for the read's first or last three polls and for at least half its polls, SHALL list the slot in `vo_box_rfid` `blank_tags`. `VO_BOX_RFID_BLANK_TAG SLOT= FILAMENT= COLORS=` SHALL set the slot's filament and colors at once and write that tag when it next comes past in a read of the slot, after it was away from the reader for three polls in a row. While a print runs, it SHALL refuse a slot the print uses or may switch to. `IGNORE=1` SHALL never ask about that tag again.

#### Scenario: Blank tag comes past
- **WHEN** a blank tag comes past the reader while a slot with filament is read and QIDI accepts no tag
- **THEN** Valve Oil UI and the VO screen ask which filament the slot's spool is

#### Scenario: The other slot's blank tag
- **WHEN** a blank tag stays at the reader for most of the read
- **THEN** nothing is asked for the slot being read, and an answer for that tag doesn't write it

#### Scenario: Answer
- **WHEN** the operator picks a filament and colors for the slot
- **THEN** the slot is set to them at once, a read of the slot starts unless a print runs, filament is loaded from the Box or at its hub, or the Box is busy, and the tag is written and read back as it comes past, so QIDI's read takes the written filament

#### Scenario: Answer during a print
- **WHEN** a running print uses the slot or may switch to it
- **THEN** Valve Oil UI and the VO screen don't ask, and the command refuses the answer

#### Scenario: Write stopped partway
- **WHEN** a read of the slot finds the answered tag holding a block other than the answer's
- **THEN** the tag is written again as it comes past, and QIDI's read doesn't take the partial block

#### Scenario: Tag refuses the write
- **WHEN** the answered tag can't be written, such as one with its lock bits set
- **THEN** the question ends, that tag isn't asked about again, the console says so, and the slot keeps the answer

#### Scenario: Write not read back
- **WHEN** the read that writes the tag ends before the written tag comes past again
- **THEN** Valve Oil reads the slot once more

#### Scenario: Question ends
- **WHEN** the operator chooses not to be asked for that spool, the slot's filament leaves its inlet, or a read of the slot finds a tag QIDI accepts
- **THEN** the slot is no longer listed
