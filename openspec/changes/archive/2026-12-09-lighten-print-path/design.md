## Context

The performance review of 2026-12-08 (findings klippy-motion-1 to -4 and -6, klippy-background-9 and -10, extras-core-3, -5, -9 and parts of -10) measured the Python Klipper runs per G-code line, per move, per second of status, and per driver reply. Pure Python on the printers runs about 44 to 60 times slower than in an arm64 Debian bullseye container with Python 3.9, the factor this lane's batch runs matched against the Max 4's archived 686 s for the field print.

Every change here keeps behaviour. Batch mode is the proof for the print path. The field print (`gear-knob`, 656,544 lines) runs through `klippy.py -i` and through `virtual_sdcard`, with fade at 10 mm and with fade off, and each run hashes the arguments of every `trapq_append` and decodes the steps sent to each board.

## Goals / Non-Goals

**Goals:**
- Shorter main-loop stretches while a print file is read, without changing moves, steps or the step lead.
- Less main-thread CPU per line and per move, with identical moves and steps.
- Less steady CPU from status passes, driver replies and polls, with the same answers.

**Non-Goals:**
- A shorter first lookahead flush after a standstill (klippy-motion-5). It shortens the 1.95 s step lead at every restart.
- Skipping an unchanged fuzzy-skin `SET_EXTRUDER_ENABLE`. It drops console and log lines.
- Dropping the `G4` dwells between the Max 4's arm frames, or the `$0x39` log lines. Both change what the printer does or logs.
- The plain-move parse and comment skip on QIDI's Klipper. Its `_process_commands` is patched only where the vendor copy matches, and the gain there is the same few microseconds a line.

## Decisions

- **Timed yield at the end of the reader's loop body.** After each line, and after the "skip around" seek, the reader pauses until now once 25 ms have passed since it last let timers run. At that point the loop's state is the same as at the 8 KB read's `continue`, and the G-code mutex is free, so the only new interleaving is a Moonraker or console script taking the mutex between two lines, as it already can after any line in which the toolhead paused. In the priming states the flush timer returns at once, so motion start and the step lead don't move. In the main state the flush timer can now run between lazy flushes and see a runout up to one stretch sooner; `print_stall` and the Stats `buffer_time` show whether that matters (task 3.1). 25 ms is never reached in the container, so batch mode can only show that nothing else changed; a scaled-down copy (25 ms / 44) gives the stretch counts.
- **Plain-move parse.** A stripped line matching `G[01](?: [XYZEF]-?[0-9]*\.?[0-9]*)+` is split on single spaces. The handler is still looked up with `gcode_handlers.get(cmd, cmd_default)`, the bound default taken once per script, because the G-code flow harness tells the dispatcher from `register_command` by that call. The general path keeps its regular expression with index tests in place of the joins.
- **Comment lines.** Skipped inside `_process_commands`, so `vo_cancel_probing`'s wrapper and the flow harness see every script as before, only while ready and without an acknowledgement, and logged at debug level as `cmd_default` logs them.
- **Four-axis code.** The general code stays for any other axis count. The written-out arithmetic adds in the order `sum()` did, and `calc_junction` takes the same minimum.
- **Mesh lookup.** `calc_z` inlines `_get_linear_index` and `lerp` with each expression kept, `split()` looks the start offset up on its first traverse step, `abs(d) > 1e-10` replaces `isclose` (the same for finite values), and the faded-out move builds one list.
- **Status pass.** After the identity test, `res == lres` skips an object whose status equals the last one. Every per-key comparison of an equal dict is false, so the same updates go out. A status holding the same NaN object twice is no longer resent every second.
- **`vo_cancel_probing`.** The wrapper takes `(commands, need_ack=True)` and returns straight to the vendor function for a script inside one already noted. The frame walk that would remove the wrapper is left for later; it depends on a local variable's name in three copies of one function and on the printers' greenlet.
- **Step-loss poll and guard hop.** `save_variables.allVariables` (what its status holds under `variables`), `print_stats.state`, the kinematics' `homed_axes`, and the X/Y enable lines looked up once at ready. The guard's reply handler returns on the serial thread when no touch is watched, no question of its own waits, and no `arm()` runs; `_rx` would drop such a reply. `arm()` counts itself running from before it clears the acknowledgements until it returns.
- **Arming waits.** `_wait` sleeps on a reactor completion that each arming reply and a shutdown complete, and on its deadline. Replies arrive about 4 ms apart, so the guard answers as soon as the last one is in rather than on the next 5 ms tick.
- **Printer warnings.** The input shaper, board report and Klipper fallback warnings are worked out at most every 5 s (`SETTLED_POLL`), and again whenever the board reports are read. The step-loss, closed-loop and humidity warnings stay live. The pending-work warnings are kept until `_refresh_pending` reads the files again (its 5 s clock) or the installed release changes; the unknown-filament warning until its 5 s check.
- **Phase correction.** One driver-setup check per motor from `_apply`'s last pause (after `wait_moves`) to the end of `_settle`'s status, where nothing else runs.
- **Accelerometer batches.** A batch whose sample times all fall inside the current window is flattened with `array("d", chain.from_iterable(data))` and its minimum and maximum time checked from the array; any other batch takes the sample-by-sample path.

## Risks / Trade-offs

- [The timed yield lets the flush timer see a runout sooner] → It happens only when the planned buffer is already within one stretch of the runout mark. Task 3.1 compares `print_stall`, near-runout `buffer_time` samples and underrun reports before and after on the Max 4.
- [Input shaper and fallback warnings show up to 5 s later] → They follow calibrations and Klipper starts, which take longer than that.
- [The guard skips replies while nothing waits] → Every reply it skips is one `_rx` drops. A reply to the guard's own question arrives after `waiting` is set, and arming replies after `arming` is raised.
