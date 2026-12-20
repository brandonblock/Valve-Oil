## Why

A Box reads a spool's tag only while the tag passes its reader, and the spool turns only as far as the slot's motion turns it:

- 2026-11-16, Plus 5, one USB Box with the Valve Oil Box firmware: backward slot motion turned the spool, and a full turn took 450 to 650 mm of it. A tag was selectable over only 10 to 30 mm of each turn, and a tag on the side facing away from the reader never (`hardware-and-protocols.md`).
- QIDI's read, on insert or from **Read RFID**, feeds the slot toward the hub while the reader polls, so the spool turns only as far as the filament feeds. A tag outside that arc is never read.
- 2026-12-17 to 2026-12-19, the same Plus 5, five Klipper starts: slot 1C logged `did not recognize the filament` every time, and 1A and 1D never confirmed a tag. A manual read of all four slots with no motion found no tag at either reader.

Today a spool that doesn't read can be checked only with `VO_BOX_RFID_REPORT`, turning the spool by hand, or the `VO_BOX_RFID_TEST` tool, which sets nothing.

## What Changes

- `VO_BOX_RFID_SCAN SLOT=` turns the spool on an empty slot backward, up to 700 mm, a little over one full turn, polling the reader every 10 mm, and stops when a tag comes past.
- QIDI's own slot read then reads the stopped tag, so the slot's filament, Spoolman, and the logs are set as when filament is inserted.
- A tag at the reader before the turn may be the other slot's, since each reader serves two slots, so it counts only once it has been gone for twenty polls (200 mm). A spool's own tag is gone for 420 mm or more of each turn.
- With no tag in a full turn the console says to turn the spool over or tag that side, and with a blank tag it points to `VO_BOX_RFID_WRITE`.
- A slot with filament at its inlet is never turned, as for the tag writer.
- When QIDI starts a read on the reader during the turn, such as for filament put in the other slot, the spool stops and the scan leaves that read alone.

Not part of this change: a scan of slots with filament loaded, and buttons in Valve Oil UI or the VO screen.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-box-heat-and-spools`: a new requirement, Box tag scan.

## Impact

- `installer/klipper/extras/box_rfid.py` and its tests.
- `docs/qidi-box.md` and `CHANGELOG.md`.
