# Open toolhead board firmware

## Why

Valve Oil patches QIDI's THR binary to fix what it can reach there, and each fix is an instruction edit that has to be found, placed, and proved again for each of QIDI's images (the `max4-thr-valve-oil-v2` and `smart5-thr-valve-oil-v2` builds). Some known faults can't be fixed that way within the space an edit has. The load cell homing check triggers on a single reading and has no way to notice that readings stopped, so a CS1237 that dies while the nozzle is moving toward the bed never stops the move (`openspec/observations/qidi-platform.md`). The same readings hold isolated garbage values, about 4 in 150 on one Max 4.

The THR runs Klipper on an STM32F103-compatible chip, and QIDI's image differs from upstream mainly by its load cell commands. The maintainer wants a THR image built from source.

## What Changes

- An open THR firmware: upstream Klipper at the commit QIDI's own Klipper is built on, a patch, a C module with QIDI's load cell commands written from the protocol, and one configuration for every supported printer (`firmware/thr-open/`).
- A build in a pinned container that always gives the same bytes, and a check that runs the image and QIDI's in emulation from reset, over the serial protocol, against a modelled load cell.
- The board stops Z homing when the load cell gives no usable reading for 10 ms, reads only its limits, or doesn't keep its configuration. QIDI's Klipper module already reports that as `WEIGHT sensor error`.
- Every install and update moves every supported printer's THR to it, from QIDI's image or any earlier image of Valve Oil's, on every admitted bootloader. The patched images aren't built anymore.
- The boot rescue also covers an image that was written completely and never answers, which it couldn't replace before. Every flash arms it, and it ends once Klipper has connected to the THR on the new image.
- A THR on a patched image no longer needs a copy of QIDI's image on the printer. It is rebuilt from what the THR holds.
- Input shaper calibration is asked for only when the THR moves between QIDI's image and one of Valve Oil's.
- The THR's reports of late events show in the console.

## What's left out

- Upstream's own load cell probe in place of QIDI's compiled `air` and `cs1237` modules. The design compares it and leaves it for a change of its own.
- QIDI's HX711 and static output commands. No supported printer's configuration uses them.
- The mainboard and the Boxes.

## Capabilities

### Modified Capabilities

- `board-firmware`: how an open THR image is built, what it answers, when it stops Z homing, how a THR moves to it, how a THR gets QIDI's image back from one that never answers, and when input shaper calibration is asked for.
- `install-and-update`: which THR image each printer gets.
- `klipper`: a load cell that ended a probe isn't reported as a failed endstop sync.

## Impact

- New: `firmware/thr-open/`, `firmware/thr-02.02.01.08.json`, `firmware/thr-02.02.01.09.json`, `scripts/build_open_thr_firmware.py`, `scripts/check_open_thr_firmware.py`.
- Gone: the patched images' manifests, `scripts/build_thr_firmware.py`, and `scripts/check_thr_firmware.py`.
- `scripts/flash_thr_firmware.py` picks what a rescue does from the installer's record, and takes images of two sizes.
- `installer/runtime/thr_firmware.py` takes the image from the bundle and settles the record after Klipper has connected.
- `installer/klipper/extras/klipper_health.py` shows late event reports and tells a load cell error from an endstop sync failure.
- The bundle carries the image with its sources.
