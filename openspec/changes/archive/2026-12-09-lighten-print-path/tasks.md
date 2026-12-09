## 1. Valve Oil's Klipper

- [x] 1.1 `virtual_sdcard.py`: the 25 ms timed yield at the end of the reader's loop body, the byte count without an encode for ASCII lines, and 256 KiB pieces for a 3MF unpack.
- [x] 1.2 `gcode.py`: the plain-move parse with `get(cmd, cmd_default)` kept, index tests in the general parse, an acknowledgement only when one is wanted, and comment lines skipped while ready without an acknowledgement.
- [x] 1.3 `toolhead.py`: the four-axis `Move`, `calc_junction`, `_process_lookahead` and `_do_actual_move` code, one MCU estimate per priming check, and `SET_VELOCITY_LIMIT` leaving the rollover text alone when nothing changed.
- [x] 1.4 `bed_mesh.py`, `gcode_move.py`, `exclude_object.py`, `tmc_uart.py`, and the subscription pass in `webhooks.py`.
- [x] 1.5 Batch mode, base and changed tree run one after the other: the `trapq_append` hash and the decoded step streams of the field print through `-i` and through `virtual_sdcard`, fade at 10 mm and off.
- [x] 1.6 The real `_process_commands` of both trees compared line by line over the field print, every string up to 5 characters of a G-code alphabet, and 300,000 generated move lines, with and without an acknowledgement, ready and not ready.
- [x] 1.7 TMC UART frames and CRCs compared against the bit-by-bit code for every read frame and 100,000 write frames and replies.
- [x] 1.8 Batch mode (`-o`) generates the remaining steps at exit and lets the output thread write everything queued before it stops. The step-stream tests on Linux could get an output with no steps for any motor, or one cut short, depending on which finished first.

## 2. Valve Oil's modules

- [x] 2.1 `cancel_probing.py`, `step_loss_monitor.py`, `homing_guard.py` (reply hop and arming waits), `printer_warnings.py`, `phase_correction.py`, `accel_capture.py`, and the `print_stats` state reads in `prime_handoff.py`, `chamber_exhaust_guard.py` and `print_guard.py`.
- [x] 2.2 `klipper_fixes.py`: an empty fan or pin request queue returns at once from each step flush.
- [x] 2.3 Tests: the module stand-ins read what the modules now read, an arming wait wakes at the reply and at shutdown, replies with nothing waiting skip the reactor, settled warnings follow within `SETTLED_POLL`, and an empty request queue leaves step flushes alone. Accelerometer batches compared old against new over 24,000 random batches and windows.
- [x] 2.4 `CHANGELOG.md` under 26.12.06.1.

## 3. On printers (the user runs these)

- [x] 3.4 Plus 5 with phase correction calibrated, idle: `VO_PHASE_CORRECTION_STATUS` (or Valve Oil UI's Tune → Motion) shows each motor corrected as before, and a `SET_TMC_CURRENT STEPPER=stepper_x CURRENT=<other>` turns X's correction off with "setup changed" within 5 s, and back on after setting the current back. (Plus 5, 2026-12-09, dev 8a2bf7f on Valve Oil's Klipper: `VO_PHASE_CORRECTION_STATUS` showed `stepper_x` and `stepper_y` corrected with the 2026-12-08 10:37:09 profile. `SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.972` turned X's correction off with "setup changed" within about 3 s, as the driver's globalscaler went from 194 to 176 and its run current from 1.072 to 0.972 A, and setting 1.072 back turned it on again within about 3 s.)
- [x] 3.6 ~~Optional, idle Max 4 with no print queued: batch mode of the field file on the printer's own Python, current dev and this branch, as `reduce-klipper-command-cost` task 1.4 ran it, with `vo_bed_mesh_fade_end` 10 and with fade off. Expect the main thread to drop by about 40 s and 80 s.~~ Dropped by the owner.
