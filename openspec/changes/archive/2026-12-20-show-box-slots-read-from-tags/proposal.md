## Why

Nothing on the screens says whether a slot's filament came from its spool's tag or was set by hand. A slot set from a tag and one set by hand look the same, so an operator can't tell which spools need a tag written, or whether a tag read at all. On the Plus 5 of 2026-12-19, all four slots looked set, but none had been read from a tag.

## What Changes

- `vo_box_rfid` lists, in `slot_tags`, each slot whose last read QIDI accepted a tag from, with the tag's format: QIDI, OpenSpool, Bambu Lab, Creality, and the other formats the Box reads. It's kept across restarts.
- A read of the slot that accepts no tag, or the slot's inlet sensor seeing its filament gone, ends it.
- A spool read on an empty slot's rollers keeps it until filament fed into the slot leaves.
- Valve Oil UI and the VO screen show a gold chip on the slot's tile and beside its filament, and the slot's details name the format.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-box-heat-and-spools`: a new requirement, Slots read from a tag.

## Impact

- `installer/klipper/extras/box_rfid.py` and its tests.
- Valve Oil UI's Box card and the VO screen's Box tab.
- `docs/qidi-box.md` and `CHANGELOG.md`.
