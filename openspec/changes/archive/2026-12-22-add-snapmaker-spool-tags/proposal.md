# Proposal

## Why

Snapmaker's own U1 filaments come on spools with MIFARE Classic tags, which the U1 reads to set each slot's filament and colors. On a QIDI printer, holding such a spool to the Box or the USB tag reader ends as **Tag not recognized**. The tag opens with keys derived from its UID that none of the formats the Box reads use, so the read ends as a locked tag, the USB reader saves `vo_rfid_locked_usb_reader_<time>.json`, and the spool has to be picked by hand. Valve Tag, whose reader Valve Oil's comes from, reads these tags, and the U1's firmware, published through DnG-Crafts/U1-RFID, gives the keys and the layout.

## What Changes

- The Box and the USB tag reader read Snapmaker U1 spool tags. A tag that opens with Snapmaker's keys gives its vendor, its filament's type and subtype, and up to five colors, which go through the same filament lookup as Bambu Lab and Creality tags. The tag is never written.
- The filament library has 29 Snapmaker U1 filaments, named and with nozzle temperatures from OrcaSlicer's Snapmaker profiles, so a Snapmaker spool sets the slot to its own filament, such as Snapmaker PLA SnapSpeed, and they can be picked with or without a tag. Polymaker ASA takes the drying settings of QIDI's ASA on the newest firmware, where the module held an earlier copy's.
- Spoolman tag scans name the format `snapmaker`.

## What's left out

- The tag's RSA signature. The U1 checks one over sectors 0 to 9, and a tag that opens with the derived keys is decoded without it.
- Temperatures, weight, and diameter from the tag. The library entry the tag matches sets them, as for every other format.
- A Support subtype setting a support filament. No published source says which of Snapmaker's spools carries it, so it sets the brand's plain filament of the type, which prints at the same temperatures.
- Snapmaker's Dual spool profiles, the J1 printer's copies of the U1 profiles, the Benchy tuning profile, and the abstract Breakaway Support base. Each repeats a filament that is listed.
- Snapmaker on a slot's tag chip in Valve Oil UI and on the VO screen, and the write dialog's own sentence for a Snapmaker tag. Both take a format they don't list as a generic NFC tag, so the chip shows without a name, and a refused write gives the printer's reason, in English, where the other brands' tags get a translated sentence. The VO screen's half is in `rust/`, whose program is built for the printers separately, so the two follow together.
- Writing Snapmaker tags. Other brands' tags are never written.

## Capabilities

### Modified Capabilities
- `qidi-box-heat-and-spools`: the Box reads Snapmaker tags.

## Impact

- `installer/klipper/extras/box_rfid.py` and its tests, `installer/runtime/moonraker_spoolman.py` and its tests.
- `scripts/generate_filament_catalog.py`, `installer/klipper/extras/filament_catalog.py`, and `installer/filaments/`.
- `docs/qidi-box.md`, `docs/usb-tag-reader.md`, `docs/README.md`, `docs/firmware.md`, `README.md`, and the changelog.
- `openspec/specs/qidi-box-heat-and-spools/spec.md` and `openspec/observations/qidi-box/material-metadata.md`.
