# Tasks

## 1. Prototype

- [x] 1.1 Add the board option, spi2 pins, memory sizes, move queue size, late timer behavior, and LIS2DW fix as `firmware/thr-open/klipper.patch` against the Klipper commit QIDI's is built on, and verify it applies in the build.
- [x] 1.2 Write `firmware/thr-open/qidi_thr.c` with QIDI's load cell and boot reason commands, and verify each against QIDI's image with `scripts/check_open_thr_firmware.py`.
- [x] 1.3 Add `scripts/build_open_thr_firmware.py`, and verify two builds match the checksum it records.
- [x] 1.4 Check load cell failures in emulation: a chip that never answers, dies, resets, or reads garbage while homing. `scripts/check_open_thr_firmware.py` passes.
- [x] 1.5 Verify that each supported printer's stock configuration loads in Valve Oil's Klipper and in QIDI's against the image's data dictionary.
- [x] 1.6 Describe the prototype in `firmware/thr-open/README.md` and link it from `firmware/README.md`.

## 2. Tools the hardware tests need

- [ ] 2.1 Add a manifest for the open image that the transfer tool accepts only with an explicit `--manifest`, with that manifest left out of the bundle. Verify with `scripts/check_thr_flashing.py` that snapshot, transfer, verify, and rescue accept the image's own size and refuse any other image.
- [ ] 2.2 Run `scripts/check_thr_flashing.py` and `scripts/check_thr_recovery.py` with the open image and a backup of each bootloader build under test. Verify that every interrupted transfer ends in the open image or QIDI's, as it does for the patched image. Needs from the maintainer: each test printer's `bootloader.bin`.

## 3. Hardware tests that change no firmware

The printers under test run in the order Max 4, Smart 5, Plus 5. Each finishes a numbered group before the next printer starts it. Stop at the first failure and put QIDI's image back.

- [ ] 3.1 Take a THR snapshot and copy it off the printer. Record the bootloader build, and stop here on the `0302f39c…` build, which a quiet session leaves halted. Needs from the maintainer: SSH, an idle printer, and QIDI's stock THR image for that printer.
- [ ] 3.2 Photograph the THR, read the marking on its microcontroller, and find its SWD pads (3.3V, SWDIO, SWCLK, GND) and whether BOOT0 is reachable. Needs from the maintainer: the toolhead cover off, power off.
- [ ] 3.3 Read the THR's flash through SWD without writing, and verify it equals the snapshot. This proves the way back that needs no bootloader. If the chip is read-protected or the pads can't be reached, the maintainer decides whether to go on with the bootloader as the only way back. Needs from the maintainer: an ST-Link and its wiring.
- [ ] 3.4 Rehearse the way back. Transfer QIDI's stock image with `transfer --recover-to-stock`, verify it by readback, start Klipper, then return to Valve Oil's patched image. Needs from the maintainer: OK for two flashes and one Klipper restart.
- [ ] 3.5 Record a baseline on the patched image: idle temperatures for ten minutes, 200 load cell readings, one accelerometer noise measurement, `PROBE_ACCURACY` with 20 samples, and the THR's `mcu_awake`. Needs from the maintainer: OK to heat and to move the printer.

## 4. Hardware tests with the open image and no motion

Heaters stay off until 4.4, and the printer isn't homed or moved in this group.

- [ ] 4.1 Transfer the open image with `transfer --recover-to-stock` and verify it by readback. Reset it, take a snapshot, and verify that it still equals the image. Needs from the maintainer: OK for the flash, and someone at the printer who can cut its power.
- [ ] 4.2 Start Klipper and verify that it connects, reports the boot reason, and stays connected for 30 minutes with no retransmits beyond the baseline. Restart Klipper, use FIRMWARE_RESTART, and power the printer off and on, and verify that it connects each time.
- [ ] 4.3 Go back to QIDI's image from the running open image, verify by readback, then transfer the open image again. Nothing in the later steps starts before this passes.
- [ ] 4.4 Verify every input and output against the baseline: hotend temperature at room temperature, filament switch, part fan and hotend fan with their speeds, and accelerometer noise. Then heat the hotend to 60 °C and hold it, with a hand on the power switch, and to 250 °C once 60 °C holds. Needs from the maintainer: someone at the printer, who triggers the filament switch.
- [ ] 4.5 Verify the load cell at rest and under a hand push up and down with `WEIGHTING_DEBUG_QUERY`. 200 readings hold no isolated garbage value, and the zero is within 0.1 mV of the baseline. Needs from the maintainer: a hand on the nozzle, cold.
- [ ] 4.6 Unplug the load cell with the power off, power on, and verify that Klipper reports `CS1237 timeout` and that plugging it back recovers after a power cycle. Needs from the maintainer: access to the load cell's connector.

## 5. Hardware tests with motion

- [ ] 5.1 Home X and Y, then extrude 100 mm at temperature and compare the length with the baseline. Needs from the maintainer: filament loaded.
- [ ] 5.2 Arm Z homing with the bed lowered and clear, push the nozzle up by hand, and verify that the move stops at once. Repeat ten times. Needs from the maintainer: someone at the printer with a hand on the power switch.
- [ ] 5.3 Arm Z homing with the bed lowered and clear, disconnect the load cell's SCLK or DOUT during the move, and verify that the move stops and Klipper reports `WEIGHT sensor error`. Needs from the maintainer: a switch wired into that line, since pulling the connector live could damage the board.
- [ ] 5.4 Home Z over a soft pad on the plate, then on the plate, and run `PROBE_ACCURACY` with 20 samples. The range is no worse than the baseline, and the Z position is within 0.01 mm of it. Needs from the maintainer: a foam pad.
- [ ] 5.5 Run a bed mesh, the resonance calibration, and QIDI's Z offset calibration, and verify each against the baseline. Watch the THR's `mcu_awake` during each.
- [ ] 5.6 Print a small object, then one print of at least eight hours, and verify the first layer and that the log holds no THR error, retransmit burst, or late timer. Needs from the maintainer: the prints, started while someone is home.
- [ ] 5.7 Cut the printer's power once during a transfer on a board with the `46358f30…` bootloader and SWD access, and verify that the boot service brings it back. Needs from the maintainer: OK to risk a repair through SWD.

## 6. After the tests

- [ ] 6.1 Record the maintainer's decision on shipping it. If yes, a new change replaces the THR patch manifests, admits the image in the installer, adds its build to the checks, and writes the operator documentation and changelog. If no, remove the prototype.
