## Why

Klipper's main loop on these boards (Cortex-A35, Python about 44 to 60 times slower than an arm64 container) still has stretches of 0.1 to 0.23 s while a print file is read, about 280 per two-hour print in batch mode, because the print file's reader lets other work run only at each 8 KB read and where the toolhead pauses, and the toolhead doesn't pause while it primes after a standstill. On top of that, every line and move pays for general code written for any number of axes and any parse, and several Valve Oil modules rebuild whole statuses or wake on timers to read one value. A performance review of 2026-12-08 measured each of these and checked that the cheaper code gives the same moves and steps.

## What Changes

- Valve Oil's Klipper lets the rest of the main loop run once the print file's reader has run lines for 25 ms, besides at each 8 KB read. Moves, steps and their timing are unchanged.
- Valve Oil's Klipper parses a plain `G0`/`G1` line without the general regular-expression split, writes the four-axis move maths out, looks the bed mesh up once per short meshed move, walks a `G1`'s own parameters, and skips the dispatch for comment lines from a print file, with the same moves and steps.
- Smaller per-call savings in Valve Oil's Klipper: TMC UART frames from a table CRC and a cached read frame, the status pass skipping objects whose status equals the last one, one MCU clock estimate per priming check, `SET_VELOCITY_LIMIT` leaving the log rollover text alone when the limits didn't change, a cached extruder lookup in `exclude_object`, and 256 KiB pieces when a 3MF is unpacked.
- Valve Oil's modules: `vo_cancel_probing`'s per-script wrapper takes fixed parameters and goes straight on for nested scripts; the step-loss monitor reads the values it needs instead of three whole statuses, and `vo_homing_guard` no longer sends every step-loss reply through the reactor; the guard's arming waits wake on each reply instead of every 5 ms; printer warnings work out the input shaper, board report and Klipper fallback warnings at most every 5 s and keep the pending-work and unknown-filament warnings until their inputs are read again; phase correction checks each motor's driver setup once per settle; accelerometer captures copy a batch inside one window in C; `print_stats`' state is read directly where only the state is wanted.
- QIDI's Klipper: an empty fan or pin request queue returns at once from each step flush.
- Batch mode (`klippy.py -o`), used only by tests, generates the remaining steps at exit and writes everything queued before it stops, so its step streams are complete.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: the print file's reader shares the main loop, and comment lines from scripts are skipped on Valve Oil's Klipper as blank lines are.

## Impact

- Valve Oil's Klipper: `klippy/extras/virtual_sdcard.py`, `klippy/gcode.py`, `klippy/toolhead.py`, `klippy/extras/bed_mesh.py`, `klippy/extras/gcode_move.py`, `klippy/extras/exclude_object.py`, `klippy/extras/tmc_uart.py`, `klippy/webhooks.py` (the subscription pass only), and `klippy/serialhdl.py` with `gcode.py`'s exit for batch mode only.
- Valve Oil's modules: `cancel_probing.py`, `step_loss_monitor.py`, `homing_guard.py`, `printer_warnings.py`, `klipper_fixes.py` (the fan and pin request queue), `phase_correction.py`, `accel_capture.py`, `prime_handoff.py`, `chamber_exhaust_guard.py`, `print_guard.py`.
- Tests: the Klipper module tests and their shared reactor stand-in.
- `CHANGELOG.md`.
