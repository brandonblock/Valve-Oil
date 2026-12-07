# Design

## Context

See proposal.md for why. The step lead (1.95–2.2 s, `klipper/klippy/extras/motion_queuing.py` `BGFLUSH_SG_*`, with `toolhead.py` `BUFFER_TIME_HIGH` 2.5) and the main-loop block report (`installer/klipper/extras/klipper_health.py` `LoopBlockWatcher`) shipped in 26.11.30.1. This change adds them to the spec unchanged.

What the code does today:

- Valve Oil's Klipper generates steps in `MotionQueuing._advance_flush_time`, reached from the background `_flush_handler` and from drip moves (homing and probing). It knows `last_step_gen_time`, the print time up to which steps exist, and `need_step_gen_time`, the end of the queued motion. Nothing compares them with the MCU's current print time.
- After the toolhead has been still, `ToolHead._calc_print_time` restarts motion at least `BUFFER_TIME_START` ahead of the MCU. A `G4` dwell leaves a gap with no moves and no restart. In both gaps steps can be generated behind the MCU with nothing due, so "steps generated behind the MCU" alone isn't an underrun.
- `motion_report` is always loaded (by `stepper.py`). Its `DumpTrapQ.extract_trapq(start, end)` returns the toolhead's and extruders' moves in a print-time span, queued or finished, with their direction ratios (`trapq_extract_old`). It skips the null moves that fill gaps only among queued moves. Finished ones include null moves and the zero-length marker `SET_KINEMATIC_POSITION` leaves, which QIDI's homing runs before each home, so the caller drops moves with no speed.
- `LoopBlockWatcher` runs in its own thread on Valve Oil's Klipper only (`supported()` checks the reactor's `_recent_eventtime`). It samples the main thread once the loop has been stuck 0.1 s and logs blocks of 0.4 s or more, but keeps no history.
- `vo_step_loss_monitor` reads one motor at a time and schedules the next read 0.25 s after the last one was sent, alternating motors, so each motor is read about every 0.5 s. `_check` needs `CONFIRM_READS` (2) over-threshold reads of the same motor in a row. `_report` writes the console and `klippy.log` lines and starts the pause, cancel, or recovery.
- Resonance tests run in one of three places. On Valve Oil's Klipper it's the tree's `resonance_tester.py` (`ResonanceTestExecutor.run_test`). On QIDI's Klipper with sweeping on, it's `resonance_sweep.run_sweep`. On QIDI's Klipper with sweeping off, it's QIDI's own test. The first two loop over `(time, accel, freq)` and print `Testing frequency N Hz` at each whole hertz.

## Goals / Non-Goals

**Goals:**

- Detect an underrun where it happens, in step generation, with no false reports when motion starts after the toolhead was still.
- Reuse the block watcher's samples and the underrun record in slip reports, with no new polling.
- Set the confirmation gap from a measurement, and keep today's behavior if the measurement says the gap would be unsafe.

**Non-Goals:**

- Underrun detection on QIDI's Klipper. It keeps 2–3 s of steps, and its flush code is vendor code we'd have to patch at runtime.
- Underruns of the QIDI Box slot motors, which have their own step timeline (`compat_generate_steps`).
- Shake&Tune's resonance tests. They don't run through either test loop, and a slip during them still gets the monitor's normal report outside a print.
- Pausing a print for an underrun alone. On printers without the monitor the warning is the only action.

## Decisions

### Detect underruns in `motion_queuing` step generation

Before `_advance_flush_time` generates steps, it compares `last_step_gen_time`, the start of the span it's about to generate, with the MCU's estimated print time. When the span starts behind the MCU, steps for it might already be due. `motion_queuing` hands `(start, est_print_time)` to `reactor.register_callback`, which sends a `vo_motion_queuing:late_step_gen` event outside the flush, since the flush runs under `assert_no_pause`. That happens at each motion start after the toolhead was still, too, so it's only a candidate.

The check is one `estimated_print_time` call per flush, a few per second while moving. It sits in `_advance_flush_time`, so drip moves are covered too. It is skipped in batch mode, where the MCU clock is simulated.

The candidate is an underrun only if the toolhead or an extruder has real moves in `[start, est_print_time)`, read through `motion_report` (next decision). After an idle restart or a dwell there are none. The lateness is the estimated print time minus the start of the first such move, or minus `start` when a move spans it. Tracking motion restarts from `toolhead:sync_print_time` was considered first and rejected. It misses dwells, and when the G-code reader resyncs the toolhead before the flush timer runs, the restart time hides the underrun of the moves before it.

Alternatives considered:
- The toolhead's `print_stall` counter. It counts the G-code input running dry, which a block also causes, but it ticks without an underrun and doesn't measure lateness.
- Comparing `LoopBlockWatcher` block lengths with the lead. That's indirect, and the lead varies within the 1.95–2.2 s batch.
- The mainboard's `Timer too close` output. It was absent from both field underruns examined.

### Step generation catches up at once after a block

Upstream's `_flush_handler` adds steps a batch of `BGFLUSH_SG_HIGH_TIME - BGFLUSH_SG_LOW_TIME` (0.25 s) past the last step generation whenever any lead is left, for run-to-run reproducibility, and generates up to the high mark only once the lead is gone. After a block that leaves a short lead, that's a quarter second per turn of the main loop. The first forced 1.5 s block during `SHAPER_CALIBRATE` on the Max 4 (2026-12-07) left a lead of +0.65 s. The accelerometer's 1.5 s backlog then held the loop for 0.18–0.49 s five times in 2 s (`lis2dw.py` `_process_batch`), and with 0.25 s added per turn the lead fell to −0.62 s, so the boards ran out twice, 219 and 688 ms late. The lead was 2.15 s when the block began.

Valve Oil's `_flush_handler` batches only while the lead is at least `BGFLUSH_SG_LOW_TIME - batch` (1.7 s), which covers the steady state, where it wakes at 1.95 s. Below that, it generates up to `est_print_time + BGFLUSH_SG_HIGH_TIME`, still capped by the planned moves. One catch-up generates up to about 2 s of steps in one call, which takes longer than a batch, but that happens only after a block, when the lead is what matters.

This didn't stop that run from underrunning. Rerun with the fix, steps reached the end of the planned moves at once, +1.15 s at release, and the boards then ran out where the planned moves ended, 88 and 574 ms late. The resonance test plans its moves on the main loop, which the backlog held for 0.46, 0.38, 0.56 and 0.22 s. The step lead covers a lone block, and the spec says so. A block during accelerometer streaming brings its own backlog, and the underrun warning reports what follows. Planning further ahead would delay pauses, cancels and speed changes past 2.5 s, and stopping the backlog from holding the loop is upstream sensor code, so neither is part of this change.

v0.14 already generates steps on threads in `chelper` (`steppersync.c`), but only up to the time the main loop's flush timer hands them. Letting those threads advance on their own would remove the dependence on the loop's turns. It's a large change to Klipper's core and out of scope.

### `klipper_health` reports underruns and keeps the history

`vo_klipper_health` handles the candidate. It reads the moves in the late span from `motion_report`'s toolhead and extruder trapq dumps, leaving out moves with no speed and toolhead moves with no X, Y, or Z ratio (an extrude-only move, which the extruder's dump reports), drops the candidate when there are none, and otherwise names which of X, Y, Z, and the extruder moved, and sends `vo_klipper_health:underrun` with the print time the late steps started, the lateness, and the axes. It logs a `vo_klipper_health:` line and writes the console line with `respond_info`, which raises no warning banner (printer-diagnostics' fault-line rule). Reports are limited to one every 10 s with a count in between, as for blocks. It keeps the latest 100 underruns, and `LoopBlockWatcher` now also keeps the latest 100 ended blocks of 0.1 s or more as `(end, duration)`, which covers minutes even at the 88 blocks of 0.1 s or more per 45 minutes measured on the Max 4. A `recent_events(since, until)` method returns both, with blocks `None` where the loop isn't watched. The deque append happens on the watcher thread and the copy on the main thread, each a single step under the GIL.

The alternative of logging from `motion_queuing` itself would put Valve Oil reporting into the tree and leave the slip report two places to ask.

### The monitor reacts to underruns, reports context, and confirms sooner

- **Underrun event.** On `vo_klipper_health:underrun`, if X or Y moved and the monitor is watching, it schedules a read of each motor, the first 0.1 s after the event, so the late steps have run. A read already in flight finishes first, because replies carry no request id and a late reply to a dropped read would be taken for the new one. The usual `_check` confirmation applies, so a print stops only for a confirmed slip.
- **Context.** `_check` records when a motor's first over-threshold read was sent. `_report` asks `vo_klipper_health.recent_events` for `[first_over - 5 s, report time]` and adds the longest block and any underrun, or says there was neither. On QIDI's Klipper, where `vo_klipper_health` has no watcher, nothing is added. 5 s covers the 1.2–1.6 s it took reads to resume after the 29.1 slips, plus confirmation. The window runs to the report, not the first read, because an underrun is recorded only when Klipper gets to check it. In the forced 2.5 s block on the Max 4 that came after X's first over-threshold read, and X's report said the boards hadn't run out while Y's named the underrun.
- **Faster confirmation.** After an over-threshold read, `_rx` schedules the same motor next, `CONFIRM_GAP` after the reply, instead of the other motor at `sent + POLL_INTERVAL`. Two reads in a row are still needed. `VO_STEP_LOSS_CORRECT`'s settle reads are unchanged.

### `CONFIRM_GAP` comes from a lag trace, with a fixed rule

A development module, `scripts/xy_lag_trace/`, set up like `scripts/box_trace/` and never shipped, reads both motors' position error as fast as `cl_interface` allows, one request in flight, with the step-loss monitor off, since replies can't be told apart. It logs each reply's deviation from a baseline taken at rest, with the toolhead's velocity and acceleration at the send time (from `motion_report`). A G-code file in the same folder homes, then runs X, Y, and diagonal moves at 5,000, 10,000, 20,000 and 30,000 mm/s² (the Max 4's `max_accel`) up to 565 mm/s, then homes again so a real slip shows. Someone at the printer runs it.

The rule:
- If no read during the trace, without a slip, reaches 384 counts (half the threshold), `CONFIRM_GAP` is 0, which means the next read follows the reply at once.
- If reads reach 384 but none reaches 768, `CONFIRM_GAP` is 0.1 s.
- If any read without a slip reaches 768, fast confirmation is dropped. The monitor keeps alternating, and the "checked again at once" scenario comes out of the delta before archive.

The alternative of picking a gap now (for example 50 ms) risks pausing good prints on a lag nobody has measured.

The trace ran on the Max 4 on 2026-12-07, on Valve Oil's Klipper with the monitor off: 2,363 reads of each motor in 67 s, with no underrun or main-loop block of 0.1 s or more. The largest deviation was 455 counts on Y and 416 on X, at 25,000 mm/s² or more for Y and 15,000 or more for X, and up to 395 counts while cruising at 565 mm/s. So `CONFIRM_GAP` is 0.1 s. The homes before and after the trace can't rule out a slip on this printer. Two homes with no motion between them, the operator's and the trace file's own, already differed by 1.3 mm on Y and 1.6 mm on X, and the homes after the trace by 0.6 and 2.0 mm. The reads rule it out instead. A slip leaves a motor's deviation a whole number of cycles (1,024 counts) off for the rest of the trace, and none reached 768.

### Resonance tests record when each hertz starts

`vo_resonance_sweep`, which loads on both Klippers, keeps a `TestProgress` record of the running test: the axis name, and the print times it starts, reaches each whole hertz, and ends. Each comes from `toolhead.register_lookahead_callback`, which gets the print time of the last queued move without flushing the lookahead, so the test's moves plan as before. Print times matter because moves are planned up to 2.5 s ahead. A flag cleared when the test code returns would miss slips in the last 2.5 s of the sweep, and mapping wall-clock time to the `Testing frequency` messages would be up to 2.5 Hz off at the default sweep rate. Tracking errors are logged and never stop a test.

- On Valve Oil's Klipper, the tree's `ResonanceTestExecutor` gains an `on_frequency` hook, called at each whole hertz where it prints `Testing frequency`. `vo_resonance_sweep` wraps the executor's `run_test` with the record's begin and end and points the hook at it.
- On QIDI's Klipper, `run_sweep` marks each whole hertz, and `SweepingTest.run_test` wraps both its sweep and QIDI's own test, which runs when sweeping is off. QIDI's test reports no frequencies, so the record has the axis, start, and end only, and the monitor gives the shorter message.
- Where `vo_resonance_sweep` stood down because QIDI's tester differs, there's no record, and a slip gets the normal report outside a print.

The monitor turns its last good read's and first bad read's send times into print times (`mcu.estimated_print_time`) and asks the record which test and frequencies they fall in.

## Risks / Trade-offs

- [A false underrun from a move that starts just after the late span] → Only moves that start before the estimated print time count, and tests cover the idle restart and dwell cases. The report has no action besides the monitor's extra reads, so a false one costs a log line.
- [A candidate at every motion start after idle] → Its check reads a handful of moves at most, since `trapq_extract_old` stops at the first move that ended before the span, and history is kept 30 s.
- [The extra reads after an underrun land on a jolt's transient] → They go through the same two-read confirmation, and the lag trace measures transients at full acceleration.
- [A test that fails part way] → The record's end is still set, from the lookahead callback queued in the wrapper's `finally`. Callbacks from an earlier test write to that test's own record, which the next test replaces.
- [Hardware checks need printer motion, which Claude doesn't run] → Tasks that need motion are marked for the operator. Unit tests cover the logic without a printer.

## Migration Plan

None. No settings or saved variables change. Rolling back is installing the earlier release.

## Open Questions

- How do the late steps restart on the mainboard without a `Timer too close` line? This doesn't change the host-side detection, and it's recorded as **Unresolved** in the observations.
