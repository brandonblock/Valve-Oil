## Why

A spool with a blank tag reads as a spool with no tag. QIDI's read on insert, and at every Klipper start, finds nothing it accepts, and the slot keeps whatever filament it had. Valve Oil can write tags (`VO_BOX_RFID_WRITE`), but only when the operator knows the tag is blank and runs the writer:

- 2026-12-17 to 2026-12-19, Plus 5, one USB Box with the Valve Oil Box firmware: reader 1, serving slots 1A and 1B, saved a report of a blank tag (block 4 all zeros) at reads of both slots, and neither slot set a filament from it.
- Each reader serves two slots, so a blank tag seen during one slot's read may be on the other slot's spool, which doesn't turn during that read.
- With filament fed, the writer asks the operator to turn the spool by hand, since the slot motor can't turn it without feeding filament.

## What Changes

- A slot read that QIDI accepts no tag from, of a slot with filament at its inlet, lists the slot in `vo_box_rfid` `blank_tags` when exactly one blank tag moved during it: away from the reader for the read's first or last three polls and for at least half its polls. A tag at the reader through most of the read is the other slot's.
- Valve Oil UI and the VO screen ask which filament the spool is, with the tag writer's filament and color pickers, on a slot whose filament can be set now: with the Box free, or a slot a running print doesn't use.
- `VO_BOX_RFID_BLANK_TAG SLOT= FILAMENT= COLORS=` sets the slot's filament and colors at once, then starts QIDI's read of the slot, which feeds its filament and turns the spool, unless a print runs, filament is loaded from the Box or at its hub, or the Box is busy. While a print runs, it refuses a slot the print uses or may switch to. As the tag comes past in a read of that slot, after it was away from the reader for three polls in a row, it's written, read back, and handed to QIDI's read, which takes it as any tag's. A tag that leaves mid-write is written on its next pass, and one a write left partway isn't taken as it is. A tag that refuses the write ends the question and isn't asked about again.
- `IGNORE=1` never asks about that tag again. Pulling the slot's filament out, or a read finding a tag QIDI accepts, ends the question. Questions and answers are kept across restarts.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-box-heat-and-spools`: a new requirement, Blank spool tag question.

## Impact

- `installer/klipper/extras/box_rfid.py` and its tests.
- Valve Oil UI: a notice with the tag writer's pickers, and the command builders.
- VO screen: a notice, and the command builders.
- `docs/qidi-box.md`, `docs/settings.md`, and `CHANGELOG.md`.
