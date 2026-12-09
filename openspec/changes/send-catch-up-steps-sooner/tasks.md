## 1. Step generation

- [x] 1.1 `motion_queuing._flush_handler`: when a catch-up starts with less than 0.7 s of steps ahead, generate to 0.7 s ahead with `partial` first, then to the usual target in the same run. Verify `test_step_underrun.py`: the existing catch-up tests pass unchanged, and new tests check the first part is generated and sent in its own call before the rest, from a motion start, at no lead, and with up to 0.65 s ahead, and that a catch-up starting past 0.7 s is one call.
- [x] 1.2 `steppersyncmgr_gen_steps` takes `partial`, and `stepcompress_flush_partial` leaves queued a move that reaches the last step queued. Verify `test_step_flush_parts.py`: steps flushed in two parts give the messages one flush gives at five split points, the first flush sends moves, and a plain flush at the split groups differently.
- [x] 1.3 Rebuild `c_helper.so` and `_chelper_cdef.py` with `scripts/build_klipper_chelper.py --install`, and pin the library's hash, size, and the sources digest in `installer/runtime/klipper_tree.py`. Verify the script without `--install` rebuilds the same library.

## 2. Batch mode

- [x] 2.1 Compare old and new trees' decoded step streams per stepper in Klipper's batch mode on the field PLA G-code, with and without phase correction, as plain batch mode runs it and with the real flush handler driven by a virtual printer clock (motion restarts after each stop, blocks of 0.6, 1.5, and 2.5 s). Plain batch mode doesn't use the handler, and its streams are identical, ending with the motors-off commands. With the handler, each tree gives the same streams run after run, and the 614 split catch-ups change 1,536 of 194 million steps by at most 0.94 µs with phase correction (2,091 by at most 3.15 µs without), and add or drop a back-and-forth step pair at a turnaround 3 times (2 without). That is where itersolve restarts its search and a flush moves the clock base, as at every 0.25 s batch. With plain flushes at the split instead of `partial`, a 1 MB part of the same G-code changed 3,073 extruder steps by up to 24 µs.
- [x] 2.2 Measure, with phase correction on, the time from the start of a catch-up to the return of the call that hands its first steps to the serial queue, before and after, and the process CPU. Four runs of each tree, alternated: at the 213 motion starts the median went from 3.89–3.96 ms to 0.97–1.01 ms and the largest from 7.05–7.90 ms to 1.85–2.49 ms. After the 401 blocks the median went from 3.43–3.62 ms to 0.99–1.05 ms. The whole catch-up and the process CPU (34.3–36.3 s against 34.6–35.6 s) stayed within run-to-run noise. At about 44 times the container's time, a motion start's first steps reach the serial queue after about 44 ms instead of 172 ms on the printers.

## 3. Tracer

- [x] 3.1 `scripts/xy_lag_trace/dev_xy_lag_trace.py` logs each catch-up's first-step and last-step times to `klippy.log`, on every printer. Verify `test_xy_lag_trace.py`.

## 4. Printers

- [ ] 4.1 **(operator)** On the Plus 5 with phase correction calibrated and on, or the Max 4 with its profile, with someone at the printer: install an origin/dev build with `scripts/build_copy_dry_run.sh --host <printer-ip> --install` and the tracer with `scripts/xy_lag_trace/xy_lag_trace.sh install qidi@<printer-ip>`. Home, then run the same moves twice, each a few moves after an `M400` so every one starts from a stop, for example `G28`, then ten times `G1 X100 Y100 F12000`, `G1 X250 Y250`, `M400`, `G4 P500`. Then install this build and the tracer again and repeat. Compare in `klippy.log`:
  - `dev_xy_lag_trace: catch-up:` lines: on this build, `sent after` for the first steps is about a quarter of `all sent after`, the `to +0.700 s` part comes first, and `ms to spare` is positive on every line. On origin/dev the two times are equal.
  - `Stats` lines while the moves run: `buffer_time=` reaches about 2 s as on origin/dev.
  - No `so the boards ran out of steps` line in the console or `klippy.log`.
  Then remove the tracer with `xy_lag_trace.sh remove` and leave the printer on an origin/dev build.

## 5. Release

- [x] 5.1 No `CHANGELOG.md` line, since nothing an operator sees or sets changes.
- [x] 5.2 `openspec validate send-catch-up-steps-sooner --strict` and `.venv-thr/bin/python scripts/check_changed.py` pass.
