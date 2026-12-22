# Tasks

## 1. The image

- [x] 1.1 Add the board option, spi2 pins, memory sizes, move queue size, late timer behavior, and LIS2DW fix as `firmware/thr-open/klipper.patch` against the Klipper commit QIDI's is built on, and verify it applies in the build.
- [x] 1.2 Write `firmware/thr-open/qidi_thr.c` with QIDI's load cell and boot reason commands, and verify each against QIDI's image with `scripts/check_open_thr_firmware.py`.
- [x] 1.3 Add `scripts/build_open_thr_firmware.py`, and verify two builds match the checksum the manifests record.
- [x] 1.4 Check load cell failures in emulation: a chip that never answers, dies, resets, or reads garbage while homing. `scripts/check_open_thr_firmware.py` passes.
- [x] 1.5 Verify that each supported printer's stock configuration loads in Valve Oil's Klipper and in QIDI's against the image's data dictionary.
- [x] 1.6 Describe the image in `firmware/thr-open/README.md` and link it from `firmware/README.md`.
- [x] 1.7 Give the image a version of its own, `open-valve-oil.1` at first and `open-valve-oil.2` now, and verify that nothing in the installer needs a THR version to start with QIDI's.

- [x] 1.8 Report every late event at most once a second, with the count and the worst lateness, and never shut down for one. Verify with `scripts/check_open_thr_firmware.py` for a single late event, a burst, and one during homing.
- [x] 1.9 Verify in emulation that the heater turns off when its updates stop and that a homing move ends when its renewals stop, as on QIDI's image.

- [x] 1.10 Use only readings the board saw the chip finish, after spoiled readings on the Plus 5. Verify with `scripts/check_open_thr_firmware.py`, on a chip that updates while unread and during a read, that no single reading, zero, or homing start is spoiled at any phase, and that QIDI's image gives the values the board sent.

## 2. The way back, by software alone

- [x] 2.1 Add manifests for the open image, one for each QIDI image a printer can go back to, that only a source checkout holds and only an explicit `--manifest` selects. Verify with `scripts/check_thr_flashing.py` that snapshot, transfer, verify, and rescue accept the image's own size and refuse any other image.
- [x] 2.2 Run `scripts/check_thr_flashing.py` and `scripts/check_thr_recovery.py` with the open image and captured `46358f30…`, `31f8344d…`, `0302f39c…`, and `a21a3019…` bootloaders. Verify that every interrupted transfer ends in the open image or QIDI's wherever it does for the patched image.
- [x] 2.3 Confirm that the patched images' rescue leaves an image that was written completely and never answers.
- [x] 2.4 Write QIDI's image over a completely written one that never answers at the next power-on, from the installer's own record. The test flashes used `arm` and `disarm` for it, which group 7 replaced.
- [x] 2.5 Verify that recovery in emulation on each captured build, from images that hang, fault, reset in a loop, and never answer serial, at the measured catch times, with a late catch, and with power lost during the recovery.
- [x] 2.6 Accept the `0302f39c…` build for the open image, with a recovery that never lets its session go quiet.

## Rules for the hardware tests

- The Plus 5 and the Smart 5 go first, one after the other. The Plus 5's `46358f30…` bootloader waits 10 s for a catch that comes after 3.9 s, and the Smart 5's `a21a3019…` waits 5 s for one that comes after 3.3 s, so the Plus 5 has the most to spare. The Max 4 is last and off limits until the maintainer allows it.
- Every flash, every heated step, and every move needs the maintainer's explicit OK for that printer, asked for when the step comes up. An OK for one printer or step covers no other.
- Someone who can cut the printer's power is at the printer for every step that flashes, heats, or moves.
- The update timer stays stopped while the THR holds the open image. The installed tools don't know the image, and an update would stop Klipper to read it.
- Recovery is armed whenever the open image is about to be used in a way it hasn't been. While it is armed, turning the printer off and on puts QIDI's image back.
- Stop at the first failure and put QIDI's image back.

## Scope of the hardware tests

The maintainer decided that the plan went beyond what is realistically needed. The agreed scope is normal prints on the Plus 5 and a short pass on the Smart 5, and both are done. These were dropped by that decision. They weren't run and didn't pass:

- 3.7, the idle temperatures.
- 4.7, starting with the load cell unplugged.
- The counted pushes and the move that ends without a trigger in 5.2.
- 5.3, SCLK or DOUT disconnected during a move.
- 5.7, power cut during a transfer of the open image.
- 5.9, the feeler gauge.
- The full repeat of the Plus 5's list on the Smart 5.

The homing stop for a load cell that goes quiet has only run in emulation, never on a printer. 4.7 and 5.3 were the tests for it. QIDI's Z offset calibration, 5.10, wasn't run on the open image either.

## Results on the Plus 5

Bootloader `46358f30…`, December 2026. A box below is ticked when the Plus 5 has passed the step. The Smart 5 did only what its own section lists.

- 3.1 and 3.3 passed.
- 3.2 is done on Valve Oil's patched image, with the printer cold. 200 load cell readings had a median of −1225831 counts and one spoiled reading, `0xefffff`. Of 2,128 more `WEIGHTING_DEBUG_QUERY` readings at rest, 58 were spoiled, and of 1,720 `WEIGHTING_DEBUG_ZERO_DATA` zeros, none.
- 3.4 passed three times out of three. The catch's first identity request came 1.48 to 1.83 s after the kernel started, the tool started at about 8.3 to 8.5 s, and the writes ran from about 10 s to between 17.6 and 18.1 s.
- 3.5 passed. Power was cut after packet 28 of 35, and the next power-on recovered the board.
- 4.1 passed with `open-valve-oil.1` (`4e37808f…`). It was written, read back, and verified, and Klipper was ready. The accelerometer worked, with an `mcu_awake` of 1.17 against 0.37 to 0.73 on the patched image, which the design explains.
- 200 load cell readings on `open-valve-oil.1` had a median of −1226037 counts and the same noise of about 100 counts, but four outliers, `0xed7fff` twice, `0xfffed4`, and `0xffffb5`. `open-valve-oil.2` fixes the cause.
- 4.1 passed with `open-valve-oil.2` (`f0680f70…`). It was written, read back, and verified, and Klipper was ready with no `CS1237 timeout`, so clock 27 leaves DOUT high on the real chip.
- 4.2 passed with `open-valve-oil.1`. Three FIRMWARE_RESTART and three RESTART all connected, and Klipper then stayed ready for 30 minutes with no invalid bytes and no resends after connecting. `bytes_retransmit` was 9 from connecting on some starts and 0 on others.
- 4.3 passed. With `open-valve-oil.1`, turning the printer off and on while armed put QIDI's image back. With `open-valve-oil.2` running, the transfer tool wrote QIDI's image, then the open image again. Every write was verified by readback with the bootloader unchanged.
- 4.4 passed with `open-valve-oil.2`. Disarmed and turned off and on, Klipper was ready about 34 s after the kernel started, with no catch. Recovery was armed again afterwards.
- 4.5 passed with `open-valve-oil.2`. The part fan ran at 3,073, 5,263, and 7,658 rpm at 30, 60, and 100%, and at 0 when off, and the hotend fan at about 14,700 rpm. The hotend reached 60 °C in 5 s, peaked at 64.9 °C, and stayed between 60.8 and 64.1 °C over the last 40 s of a 60 s hold. It reached 250 °C in 43 s, peaked at 251.3 °C, and held between 249.3 and 250.8 °C. The filament switch followed filament in and out. There were no invalid bytes, and no resends after connecting.
- 4.6 passed with `open-valve-oil.2`. Of 3,000 load cell readings on each image, 74 were spoiled on QIDI's `02.02.01.08` and none on `open-valve-oil.2`. The good readings had a standard deviation of 127 counts on QIDI's image and 114 on `open-valve-oil.2`, where the largest was 421 counts from the median. The 3,000 took 74 s on QIDI's image and 85 s on `open-valve-oil.2`. Another 13,496 readings at rest over six minutes had none spoiled, and drifted from −2.834 to −2.847 mV as the nozzle cooled. Three pushes up read +0.49, +0.67, and +0.76 mV and three pulls down −1.49, −1.78, and −1.94 mV, and the reading returned to rest each time.
- The X and Y home of 5.1 passed with `open-valve-oil.2`. `G28 X Y` touched each axis twice, the bed stayed still, and there were no errors. The print below covers the extrusion.
- 5.2 is partly done with `open-valve-oil.2`, with `G28 Z` and pushes by hand instead of the bounded move. Six touches triggered within 10 s with the bed far below the nozzle, the seventh ended in `No trigger`, and homing started over (retry 1 of 5). The number of pushes wasn't confirmed. Homing takes its zero once, at the start, so one push held over several touches triggers each of them. The bounded move that ends without a trigger and the ten counted pushes haven't been run.
- The home that started over raised the bed about 160 mm in 20 s, untouched, with no false trigger, and homed on a pad of paper. Its checking touches were at 4.9917 and 4.9870.
- 5.4 is partly done with `open-valve-oil.2`. `G28` on the bare plate had no errors, with checking touches at 4.9906 and 4.9883. `PROBE_ACCURACY SAMPLES=20` ran three times at X160 Y160, cold, 60 touches without an error. The zeros of these homes and runs were −2.846, −2.843, −2.843, and then −2.844 mV three times. These three runs were away from the home's point.

  | Run | Range | Standard deviation | Touch height |
  | --- | --- | --- | --- |
  | 1 | 0.0163 | 0.0040 | −0.018, falling to about −0.031 over the first six touches |
  | 1, from the sixth touch | 0.0044 | 0.0014 | |
  | 2 | 0.0036 | 0.0013 | about −0.034 on average |
  | 3 | 0.0034 | 0.0011 | −0.033 on average |

  The fall didn't come back in runs 2 and 3, and its cause is unknown. The touches were about 0.033 mm below the home's, at a point 3 mm and 7 mm away in X and Y.
- With Z homed at exactly X160 Y160 and probed there, cold, the −0.033 mm didn't appear on either image. Each run is 20 touches, in mm.

  | Speed | `open-valve-oil.2`, mean (SD) | Patched, mean (SD) |
  | --- | --- | --- |
  | 5 mm/s | +0.0010 (0.0014), −0.0003 (0.0011), −0.0013 (0.0011) | −0.0029 (0.0014), −0.0038 (0.0013), −0.0045 (0.0014) |
  | 2 mm/s | +0.0149 (0.0005) | +0.0122 (0.0005) |
  | 8 mm/s | +0.0082 (0.0017) | +0.0036 (0.0021) |
  | 5 mm/s again | −0.0026 (0.0010) | −0.0058 (0.0015) |

- The mesh and resonance parts of 5.5 match between the images. Two 7×7 meshes in a row without a Z tilt adjustment had a range of 0.440 mm on `open-valve-oil.2` and 0.424 mm on the patched image. The second mesh was lower than the first on both, by 0.0125 mm on average with a standard deviation of 0.0049 around it, and by 0.0086 mm with 0.0044. `TEST_RESONANCES` peaked at 51.5 Hz on X and 46.9 Hz on Y on both, at 2.18e7 and 1.79e7 on `open-valve-oil.2` and 2.12e7 and 1.83e7 on the patched image. The raw X data from 30 to 70 Hz came at 1599.1 Hz on both, 63,917 samples in 39.97 s and 63,989 in 40.01 s.
- Neither image had invalid bytes on the link during these tests.
- The THR link had no invalid bytes and no new resends during the homing and probing.
- Accelerometer noise was 1.18, 1.24, and 1.64 on `open-valve-oil.2`, 1.19 to 1.27, 1.25 to 1.28, and 1.64 to 1.72 on the patched image, and 4.76, 5.61, and 7.11 on QIDI's. `mcu_awake` during it was 1.06 on `open-valve-oil.2`.

- A print finished on `open-valve-oil.2` with recovery disarmed. It was an OrcaSlicer badge in three PETG colours, 8 layers, with 2,400 mm of filament, in 29.3 min of printing and 30.7 min in all. `klippy.log` had no invalid bytes, no resends, and no late timer or load cell reports.

## Results on the Smart 5

Bootloader `a21a3019…`, QIDI's image `4bcc5dea…` (`02.02.01.09`), `open-valve-oil.2`, 22 December 2026.

- `thr-firmware.sh` put QIDI's image back, recovery was armed with the `stock-02.02.01.09` manifest, and the open image was written, read back, and verified with the bootloader unchanged. No power-on exercised armed recovery on this printer.
- At rest, none of 1,648 single readings and none of 752 zeros were spoiled, with a rest signal of −3.5325 mV. Accelerometer noise was 1.62, 1.44, and 1.92. There is no baseline from the patched image.
- `G28 X Y` and then `G28 Z` had no errors, with checking touches at 10.02125 and 10.0200. `PROBE_ACCURACY` with 20 samples had a range of 0.0100 mm, a standard deviation of 0.0030, and a mean of −0.018, and fell by about 0.008 mm over the run.
- A 5×5 mesh had a range of 0.727 mm. Each point was within about 0.02 mm of an earlier saved mesh of the whole bed, with a range of 0.729.
- A print finished. It was maze box sides in PLA from the external spool at 230 and 35 °C, 39 layers, in 54.5 min, the same as its earlier runs on the patched image. The nozzle stayed between 229.1 and 230.6 °C once at 230. There were no invalid bytes, no resends beyond the 9 at connecting, and no late timer or load cell reports.

## 3. Hardware rehearsal, before the open image is ever written

- [x] 3.1 Install this branch on the printer, and copy the checkout's `scripts/` and `firmware/` to a directory of their own on it, since the bundle has no manifest for the open image. Needs from the maintainer: OK for the install, which restarts Klipper.
- [x] 3.2 Record a baseline on Valve Oil's patched image: 200 load cell readings, one accelerometer noise measurement, `PROBE_ACCURACY` with 20 samples, and the THR's `mcu_awake`. Needs from the maintainer: OK to move the printer.
- [x] 3.3 Rehearse the stock round trip with `./thr-firmware.sh restore`, `install`, and `restore` again. Each ends in a verified readback and a ready Klipper. This also puts the boot rescue in place. Take a snapshot while the THR holds QIDI's image, copy it off the printer, and record the bootloader build. That snapshot is the backup for every later step. Needs from the maintainer: OK for three flashes.
- [x] 3.4 Rehearse armed recovery. Put the patched image back with `./thr-firmware.sh install`, arm with the backup, and turn the printer off and on. Verify that the THR holds QIDI's image by readback, that the events in the recovery directory show the bootloader was held before start, and that the record is gone. Do it three times. Needs from the maintainer: OK for six flashes, and someone at the power switch.
- [x] 3.5 Rehearse a power cut during the recovery. Repeat 3.4 once and cut power about two seconds after the write starts, then turn the printer on again and verify the same result. Needs from the maintainer: OK for this step on its own, since a board that isn't caught afterwards stays without an application until a later power-on catches it.
- [ ] 3.6 Optional, when the toolhead cover is off for another reason: read the marking on the THR's microcontroller and photograph the board. Nothing waits for it.
- 3.7 Dropped by the maintainer's decision, not run. Record the idle temperatures for ten minutes on Valve Oil's patched image.

## 4. Hardware tests with the open image and no motion

Nothing in this group starts before 3.3 to 3.5 have passed on the same printer. Heaters stay off until 4.5, and the printer isn't homed or moved in this group.

- [x] 4.1 With QIDI's image on the THR, stop the services, arm, and transfer the open image with `transfer --reset --recover-to-stock --confirm-write`. Read it back and verify it. Needs from the maintainer: OK for the flash.
- [x] 4.2 Start Klipper and verify that it connects, reports the boot reason and `open-valve-oil.2`, and stays connected for 30 minutes with no retransmits beyond the baseline. Restart Klipper and use FIRMWARE_RESTART, and verify that it connects each time.
- [x] 4.3 Go back both ways. First turn the printer off and on while armed, and verify that QIDI's image is back. Then write the open image again, and go back from it running with the transfer tool and QIDI's image. Needs from the maintainer: OK for four flashes.
- [x] 4.4 Write the open image again, disarm, turn the printer off and on, and verify that Klipper connects. If it doesn't, arm, which needs nothing from the THR, and turn the printer off and on. Then arm again for the steps below. Needs from the maintainer: OK for the flash.
- [x] 4.5 Verify every input and output against the baseline: hotend temperature at room temperature, filament switch, part fan and hotend fan with their speeds, and accelerometer noise. Then heat the hotend to 60 °C and hold it, with a hand on the power switch, and to 250 °C once 60 °C holds. Needs from the maintainer: OK to heat, and someone who triggers the filament switch.
- [x] 4.6 Verify the load cell at rest and under a hand push up and down with `WEIGHTING_DEBUG_QUERY`. 1,000 readings, taken at irregular moments, hold no spoiled reading, which `open-valve-oil.1` had four of in 200, and the zero is within 0.1 mV of the baseline. Needs from the maintainer: a hand on the nozzle, cold.
- 4.7 Dropped by the maintainer's decision, not run. Start with the load cell unplugged and verify that Klipper reports `CS1237 timeout`.

## 5. Hardware tests with motion

Every step here needs the maintainer's OK to move, and to heat where it prints or extrudes.

- [x] 5.1 Home X and Y, and extrude at temperature.
- [x] 5.2 Push the nozzle up by hand during a Z homing move with the bed far below, and verify that the move stops. Ten counted pushes and a bounded move that ends without a trigger: dropped by the maintainer's decision, not run.
- 5.3 Dropped by the maintainer's decision, not run. Disconnect the load cell's SCLK or DOUT during a move and verify that the move stops and Klipper reports `WEIGHT sensor error`.
- [x] 5.4 Home Z over a pad, then home Z on the plate and run `PROBE_ACCURACY` with 20 samples. The spread is no worse than the baseline from 3.2.
- [x] 5.5 Run a bed mesh and the resonance test, and verify each against the patched image.
- [x] 5.6 Print normally with recovery disarmed, and verify that the log holds no THR error, retransmit burst, or late timer report. One print each on the Plus 5 and the Smart 5, the longest 54.5 min.
- 5.7 Dropped by the maintainer's decision, not run. Cut the printer's power during a transfer of the open image.
- [ ] 5.8 Put QIDI's image back, then Valve Oil's patched image with `./thr-firmware.sh install`, and start the update timer again. Needs from the maintainer: OK for two flashes.
- 5.9 Dropped by the maintainer's decision, not run. Compare the gap at Z 0.2 with a feeler gauge on both images.
- [ ] 5.10 Run QIDI's Z offset calibration and verify it against the patched image. Not run.

### Commands for 5.1, 5.2, and 5.4 on a Plus 5

Send one command at a time and wait for each to finish. The nozzle is clean and below 40 °C with every heater off, nothing is on the bed, and nobody uses the screen or the web UI meanwhile. Someone at the printer keeps a hand on the power switch. The printer has to be running Valve Oil's Klipper, since QIDI's doesn't know `SET_HOMED` and `CLEAR_HOMED`. "Gap" is the measured distance from the nozzle to what is under it. A larger Z lowers the bed.

5.1, X and Y only:

1. Check that the gap is at least 20 mm and the toolhead's way is clear.
2. `G28 X Y` touches Y, X, Y, and X, and backs off 10 mm after each. The bed doesn't move. Klipper then has X at about 315, Y at about 7, and only X and Y homed.

5.2, straight after 5.1, which nobody has run in this form:

1. `G90`, `G1 X160 Y60 F6000`, and `M400` bring the nozzle to the front, within reach.
2. Measure the gap. If it is below 150 mm, send `SET_KINEMATIC_POSITION Z=<gap> SET_HOMED=Z`, `G1 Z150 F600`, and `M400`, which lower the bed to about 150 mm.
3. Measure again. Go on only with at least 120 mm.
4. `SET_KINEMATIC_POSITION Z=30 SET_HOMED=Z` tells Klipper the bed is 30 mm away. Probing ends at Z −5, `position_min`, and Klipper refuses any move below it, so from here the bed can rise 35 mm in all, however often it is probed. From 120 mm, 85 mm stay open. The bound holds until Z is homed or set again, so send neither.
5. `PROBE SAMPLES=1` with nobody touching the nozzle. The bed rises 35 mm in 7 s and stops with `No trigger on probe after full movement`. That error is the pass, and shows the bound. Any earlier stop is a false trigger. Measure that the bed rose 35 mm.
6. `G1 Z30 F600` and `M400` lower the bed again.
7. `PROBE SAMPLES=1`, and push the nozzle up once the bed moves, not before, since the zero is taken first. The bed stops and stays there. The console gives the Z it triggered at, and `GET_POSITION` the Z it stopped at. At 5 mm/s they are at most about 0.25 mm apart. Then `G1 Z30 F600` and `M400`.
8. Repeat step 7 until ten have passed, the last three with `PROBE SAMPLES=1 PROBE_SPEED=8`, the speed of the first homing touch, which allows 0.4 mm. If a push doesn't stop the bed, let go. The move ends by itself with 85 mm open. The test has then failed, and Z isn't homed.
9. `SET_KINEMATIC_POSITION SET_HOMED=Z CLEAR_HOMED=Z` makes Klipper forget the made-up Z and leaves X and Y as they are. Without `SET_HOMED=Z` it would count X and Y as homed even when they aren't. Check that `toolhead.homed_axes` reads `xy`.

Always give `SAMPLES=1`. The printer's default is two samples, so a plain `PROBE` lowers the bed 3 mm after the first push and rises again by itself, up to ten tries more when the two disagree.

`G28 Z` is not used here. Its first touch may travel 465 mm, and after `No trigger` it tries five more times. One push during it doesn't end it either. The bed drops 5 mm and rises up to 10 mm for a checking touch, and when nothing triggers there, homing starts over and the bed rises to the nozzle. Only pushes on all four touches, with the two checking ones within 0.03 mm, give a false zero in mid-air. The macro then lowers the bed 20 mm, and Klipper has X, Y, and Z homed and Z near 20 with the bed far lower.

After step 4, or a false zero, Klipper takes the bed to be higher than it is. Moves up stop far short of the nozzle, but a move toward Z 310 would drive the bed into its lower end, and a lazy home such as `G28 O` skips Z. So send no park, pause, unload, or print macro until Z is cleared as in step 9. Clearing moves nothing, and `G28 Z` from there is a normal home. `M84` and FIRMWARE_RESTART also clear Z, but turn the Z motors off or lose X and Y.

5.4, once 5.2 has passed:

1. Put a soft pad of at least 60 × 60 mm and 20 mm thick at the middle of the plate, with the gap still about 150 mm. `G90`, `G1 X160 Y160 F6000`, and `M400`.
2. Measure the gap to the pad. `SET_KINEMATIC_POSITION Z=<gap> SET_HOMED=Z`, `G1 Z60 F600`, and `M400`. Measure and set it again, then `G1 Z30 F600` and `M400`. Measure and set it a last time.
3. `PROBE SAMPLES=1`, then `G1 Z30 F600` and `M400`, three times. The nozzle stops at the pad, near Z 0. If nothing triggers, it ends 5 mm into the pad.
4. `SET_KINEMATIC_POSITION SET_HOMED=Z CLEAR_HOMED=Z`, then `G28 Z`. It homes within 10 mm of X 160 Y 160, on the pad, and lowers the bed 20 mm. A soft pad can make the checking touches disagree, which stops homing with a message and turns the motors off. That isn't a failure of the board.
5. After a completed home, `G1 Z100 F600` and `M400`. Take the pad off. Klipper's zero is now the pad's top, so clear Z again as in step 4, or go straight on when the motors are off.
6. `G28` lowers the bed 5 mm, homes X and Y, homes Z on the plate, and lowers the bed 20 mm.
7. `G1 X160 Y160 F6000`, `G1 Z10 F600`, and `PROBE_ACCURACY SAMPLES=20`. Each touch ends at Z −5 at the latest.

### Touch height after a home

A home puts its last touch at Z 0, not at `z_offset`. QIDI's `air.so` gives 0 as the endstop position whatever `z_offset` is, and nothing moves the zero afterwards. `PROBE` reports the touch itself as `probe at … is z=`, so at the same point that line should read 0. `z_offset` only goes into the `Result` and `probe accuracy results` lines, which are 0.075 mm higher than the touch.

The board can't tell the two apart. The last homing touch and a `PROBE` touch both run at 5 mm/s and send the same commands, with a threshold of 80 µV. A delay in the board or the load cell shifts both alike and cancels out. What is left is one reading, 781 µs or 0.004 mm at 5 mm/s, so the board's timing can't make the 0.033 mm the first three runs had. A touch that comes at a random moment within one reading gives a standard deviation of 0.0011 mm, which is about what runs 2 and 3 had.

The plate can differ between two points, but touches at one point move too. Run 1 fell 0.013 mm at one point, and the checking touches of the bare plate home were 0.009 and 0.012 mm below its first touch at one point, where equal touches read 5.000. The load cell's rest signal can also move between the zero and the touch, which nothing logs. The zeros of the three runs were the same within 0.001 mV.

The comparison at one fixed point shows that the open firmware doesn't make the difference. Touches at the home's own point are within 0.006 mm of 0 at 5 mm/s on both images, so the 0.033 mm was seen only away from the home's point. Touches at 2 and 8 mm/s both read higher than at 5 mm/s, on both images by about the same amount, so that isn't the open firmware's either, and a delay alone would not do it. Later touches read a little lower than earlier ones on both images, in these runs and between the two meshes. The cause of that, and of run 1's fall, is unknown.

## 6. Shipping

- [x] 6.1 Pin the open image in one manifest for each of QIDI's THR images, list every earlier image as superseded, and carry the image and its sources in the bundle. Verify the hash in the build, the smoke test, and `scripts/check_firmware.py`.
- [x] 6.2 Flash the bundle's image on install and update, from QIDI's image, each patched image, and `open-valve-oil.1`, and rebuild QIDI's image where no copy is on the printer. Verify each with `test_thr_firmware_flow.py`, and that unknown bytes are refused.
- [x] 6.3 Remove the patched images' manifests, builder, and checker.
- [x] 6.4 Ask for input shaper calibration only for a move between QIDI's image and one of Valve Oil's. Verify each move, a failed update, and a warning that is already due.
- [x] 6.5 Show late event reports in the console, and tell a load cell error from an endstop sync failure. Verify with `test_klipper_health.py`.

## 7. Recovery without arming

- [x] 7.1 Choose finish, overwrite, or keep from the installer's record and the journal. Verify the choice for every state with `test_thr_firmware_flow.py`, and the outcome in emulation on all four captured bootloaders with `scripts/check_thr_recovery.py`, with power cut before and after each packet.
- [x] 7.2 End the record once Klipper has connected to the THR on its new image. Verify with a Klipper that can't connect to the THR, one that fails for another reason, and one that shuts down after connecting.
- [x] 7.3 Tell the operator to turn the printer off and on when the image doesn't answer, don't write that image to the board again by itself, and show the board as waiting.
- [x] 7.4 Update the documentation, the specs, `THIRD_PARTY_NOTICES.md`, and `CHANGELOG.md`.
