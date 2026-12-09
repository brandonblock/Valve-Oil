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

- [ ] 3.1 Max 4, Valve Oil's Klipper: print the field file `/tmp/cc_field_pla/field-gear-knob-pla.gcode` with PLA temperatures and a 50 °C bed for 45 min (or the whole print) on current dev, then on this branch installed with `scripts/build_copy_dry_run.sh --host <ip> --install`. From each run's `klippy.log`: count `Reactor <t> busy for <d>` entries of 0.05 s and 0.1 s or more, and how many name `VirtualSD.work_handler` (`grep -A3 'busy for' klippy.log`); `vo_klipper_health: Klipper's main loop was blocked for` lines; `grep 'boards ran out of steps'` (must stay 0); from the `Stats` lines' `toolhead:` part, `print_stall` (must not rise) and the samples with `buffer_time` below 2.25 s (must not rise beyond run-to-run noise); Klipper's main-thread CPU from `/proc/<pid>/task/<pid>/stat` fields 14 and 15 at print start and at the cut-off. Accept when the work-handler entries of 0.1 s or more drop by at least 75 %. If the before run has few of them, record that and keep the change for its CPU saving.
- [ ] 3.2 Max 4: `G28 X Y` three times from idle. Each X and Y arm logs `vo_homing_guard: X armed, replies in <n> ms` (expect about 4 to 20 ms, or about 210 ms on mainboard firmware that holds replies back 50 ms), no `didn't confirm homing mode`, and homing ends at the usual position.
- [ ] 3.3 Max 4, during 3.1's after run: the step-loss monitor still logs its reads and a home with X/Y enabled raises no `vo_step_loss_monitor` message.
- [ ] 3.4 Plus 5 with phase correction calibrated, idle: `VO_PHASE_CORRECTION_STATUS` (or Valve Oil UI's Tune → Motion) shows each motor corrected as before, and a `SET_TMC_CURRENT STEPPER=stepper_x CURRENT=<other>` turns X's correction off with "setup changed" within 5 s, and back on after setting the current back.
- [ ] 3.5 Any printer on QIDI's Klipper: a print with part-fan changes (`M106`) and `SET_PIN` runs its fans and pins as before.
- [ ] 3.6 Optional, idle Max 4 with no print queued: batch mode of the field file on the printer's own Python, current dev and this branch, as `reduce-klipper-command-cost` task 1.4 ran it, with `vo_bed_mesh_fade_end` 10 and with fade off. Expect the main thread to drop by about 40 s and 80 s.
