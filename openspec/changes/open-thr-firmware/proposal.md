# Open toolhead board firmware

## Why

Valve Oil patches QIDI's THR binary to fix what it can reach there, and each fix is an instruction edit that has to be found, placed, and proved again for each of QIDI's images (`firmware/max4-thr-valve-oil-v2.json`, `firmware/smart5-thr-valve-oil-v2.json`). Some known faults can't be fixed that way within the space an edit has. The load cell homing check triggers on a single reading and has no way to notice that readings stopped, so a CS1237 that dies while the nozzle is moving toward the bed never stops the move (`openspec/observations/qidi-platform.md`). The same readings hold isolated garbage values, about 4 in 150 on one Max 4.

The THR runs Klipper on an STM32F103-compatible chip, and QIDI's image differs from upstream mainly by its load cell commands. The maintainer wants a THR image built from source.

## What Changes

- An open THR firmware prototype: upstream Klipper at the commit QIDI's own Klipper is built on, a patch, a C module with QIDI's load cell commands written from the protocol, and one configuration for every supported printer (`firmware/thr-open/`).
- A build in a pinned container that always gives the same bytes, and a check that runs the image and QIDI's in emulation from reset, over the serial protocol, against a modelled load cell.
- The board stops Z homing when the load cell gives no usable reading for 10 ms, reads only its limits, or doesn't keep its configuration. QIDI's Klipper module already reports that as `WEIGHT sensor error`.
- Armed recovery in the THR transfer tool. A person arms it before the test flash, and the next power-on then writes QIDI's image over whatever the THR holds. Today's rescue can't replace an image that was written completely and never answers.
- A plan for trying it on a printer in an order that rehearses the way back to QIDI's image first, by software alone.

## What's left out

- Shipping. The installer doesn't bundle, offer, or admit the image, and `thr-firmware.sh` can't write it. No printer behaves differently, so there's no changelog line or operator documentation.
- Upstream's own load cell probe in place of QIDI's compiled `air` and `cs1237` modules. The design compares it and leaves it for a change of its own.
- QIDI's HX711 and static output commands. No supported printer's configuration uses them.
- The mainboard and the Boxes.

## Capabilities

### Modified Capabilities

- `board-firmware`: how an open THR image is built, what it answers, when it stops Z homing, how a THR gets QIDI's image back from one that never answers, and what keeps the image off printers until it has been tried on hardware.

## Impact

- New: `firmware/thr-open/`, `scripts/build_open_thr_firmware.py`, `scripts/check_open_thr_firmware.py`.
- `scripts/flash_thr_firmware.py` gains `arm`, `disarm`, and images of two sizes. It is in the bundle, where it has no manifest for the open image and so refuses it. Installs, updates, and the installer's rescue use it as before.
- `scripts/check_thr_flashing.py` and `scripts/check_thr_recovery.py` take the open image and check armed recovery.
- Nothing in `installer/runtime/` or Klipper's configuration changes.
