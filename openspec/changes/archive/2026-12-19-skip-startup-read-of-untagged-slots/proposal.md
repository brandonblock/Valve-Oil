## Why

QIDI's start-up tag read (`INIT_RFID_READ`, 5 s after Klipper is ready) feeds every Box slot with filament at its inlet to the hub while its reader polls, then pulls it back, and holds Klipper's G-code queue until it ends. A slot whose tag it can't read takes about 30 s, at every start, with the same result each time:

- 2026-12-17 to 2026-12-19, Plus 5, one USB Box with the Valve Oil Box firmware, five Klipper starts: each start-up read took 129 to 130 s. Every time, slots 1A and 1D logged `read wasn't confirmed by one tag`, 1C logged `did not recognize the filament`, and reader 1 saved a report of a blank tag (block 4 all zeros). Nothing in the slots changed between starts.
- Issue #331: the same read held a Max 4's G-code queue long enough that an install's `SAVE_VARIABLE` timed out.

Reading such a slot again finds nothing new unless its spool changed. QIDI's read path, recovered on 2026-12-19 (`state-and-commands.md`), runs each slot's own `cmd_SLOT_RFID_READ` through `box_extras`' `rfid_init_read_box1`, so a single slot can be left out.

## What Changes

- Valve Oil counts, in `vo_box_tagless_reads`, each slot's reads in a row (at start, on insert, or from the slot's menu) that found no tag while filament was at its inlet. Two leave the slot out, so a tagged spool whose read missed once is read again.
- QIDI's start-up read leaves those slots out while their filament is still at the inlet and their Box runs the Valve Oil Box firmware, and the console names them.
- A read that names a tag, or any change of the slot's inlet sensor from Klipper ready on, puts the slot back in the start-up read.
- Tagged slots read at every start as before, so a tagged spool swapped with the printer off is still found.

Not part of this change: a full-turn tag scan, and spools swapped with the printer off in a slot that read no tag, which keep their saved filament until read from the slot.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-box-heat-and-spools`: a new requirement, Start-up tag read leaves out untagged slots.

## Impact

- `installer/klipper/extras/box_rfid.py` and its tests.
- `openspec/observations/qidi-box/state-and-commands.md`, `docs/qidi-box.md`, and `CHANGELOG.md`.
