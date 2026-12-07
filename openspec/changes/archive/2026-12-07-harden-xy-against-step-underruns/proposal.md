# Harden X/Y motion against step underruns

## Why

On QIDI's mainboards, a Klipper main-loop block longer than the steps already sent ends in a burst of overdue steps, which slips the Max 4's closed-loop X/Y motors. 26.11.30.1 removed most of these slips by keeping about 2 s of steps queued on Valve Oil's Klipper and by cutting the blocks that caused them. A block longer than that still underruns, and nothing says so. The slip it causes looks mechanical in `klippy.log`, takes up to a second to confirm, and spoils a resonance test's data without a word. The 2 s lead itself is in no spec.

## What we know

- **Static-recovered** (`openspec/observations/qidi-platform.md`, Late commands on the mainboard): mainboard `02.01.01.12` runs a timer whose wake time has passed at once instead of shutting down as mainline does. The Plus 5 runs the same image. The Smart 5's mainboard hasn't been checked.
- **Runtime-confirmed** (one Max 4, issue #454, 26.11.29.1 with upstream's 0.45–0.70 s lead): forced 1.5 s blocks in `SHAPER_CALIBRATE`'s X sweep at about 100 Hz and 118 Hz slipped both motors by 18 and 45 electrical cycles. The toolhead stopped 0.45–0.6 s into the block, when the queued steps ran out, and the slip came with a jolt of 21,000–36,300 mm/s² RMS as the block ended. A 0.99 s block at about 5 Hz didn't slip. Klipper didn't shut down.
- **Runtime-confirmed** (field Max 4 logs on 26.11.29.1): print slips followed blocks of 0.461, 0.505, 0.71 and 0.716 s, while other blocks of 0.424–0.472 s didn't slip. The blocks were G-code handling (`VirtualSD.work_handler`) and the RS-485 monitor's report. Garbage collection appears in none of the roughly 7,500 busy reports in #454's logs.
- **Runtime-confirmed:** the logs of the two field underruns examined (#454 and a Max 4 on 2026-11-30) have no `Timer too close` or `Rescheduled timer in the past` line, although Valve Oil's Klipper logs the mainboard's `output()` lines. The mainboard's late-timer output is no trace of an underrun, and how the late steps restart is **Unresolved**. The toolhead's `print_stall` count did go up at #454's slip.
- **Runtime-confirmed** (Max 4, monitor off): position-error reads take a median 9–13 ms and a p95 of 12.5–50 ms, and use about 42% of the bus at 19 reads per second per motor while moving at 5,000 mm/s².
- **Runtime-confirmed** (Max 4, 2026-12-07, Valve Oil's Klipper, monitor off): X, Y, and diagonal moves at 5,000–30,000 mm/s² up to 565 mm/s moved the position error at most 455 counts from rest, 59% of the 768-count threshold.
- Since 26.11.30.1, #469's reporter has run hours of homing, calibration and prints without a slip.

## What Changes

- **Underrun warning.** Valve Oil's Klipper notices when the boards run out of steps while steppers are moving, and says so in `klippy.log` and the console, with how far behind it fell and which axes were moving. On the Max 4, an underrun during X/Y motion also makes the step-loss monitor read both motors straight away instead of waiting its turn. A print still pauses only for a slip the drivers confirm. Printers without closed-loop drivers get the warning alone.
- **Slip reports name the block before them.** A slip report says how long the main loop was held, and whether the boards ran out of steps, in the seconds before the slip, or that neither happened.
- **Faster slip confirmation.** When a read crosses the slip threshold, the monitor reads that motor again after a short gap instead of on its next turn about 0.5 s later. The gap is 0.1 s, because measuring how far the motors lag at the Max 4's highest accelerations found lag over half the threshold, and a momentary lag must still not be taken for a slip.
- **Resonance tests flag a slip.** A slip during `SHAPER_CALIBRATE` or `TEST_RESONANCES` makes the console name the axis and the test frequency it happened at, say the toolhead is off position until X and Y are homed, and say the data above that frequency may be wrong. The test carries on.
- **Spec catch-up.** `printer-behavior` records the step lead 26.11.30.1 shipped (steps generated 1.95–2.2 s ahead of the boards, moves planned up to 2.5 s ahead, on Valve Oil's Klipper) and the main-loop block report the slip report builds on.

Dropped from the draft:
- Finding and removing the blocks: done for prints in 26.11.30.1 and 26.12.03.1 (command cost, the RS-485 report, Moonraker file lists, block stack logging). Garbage collection during resonance tests isn't pursued, since those blocks (1.25–1.46 s) are now shorter than the lead.
- Keeping more steps queued: shipped in 26.11.30.1.
- Rehoming instead of cancelling on a slip during print start: not pursued.
- Shutting the mainboard down on late steps: rejected, since it turns a slip into a dead print.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: the X/Y step-loss monitor (underrun-triggered reads, faster confirmation, block context in slip reports, the resonance-test flag), and new requirements for Valve Oil's Klipper's step lead, the long main-loop block report already shipped in 26.11.30.1, and the underrun warning.

## Open questions

- How do the late steps restart on the mainboard without a `Timer too close` line?
- Does the Smart 5's mainboard run late timers the same way?

## Impact

- `klipper/klippy/extras/motion_queuing.py` (Valve Oil's Klipper): underrun detection. QIDI's Klipper, with its 2–3 s lead, gets none.
- `installer/klipper/extras/step_loss_monitor.py`, `klipper_health.py`, `resonance_sweep.py`, and their tests in `installer/tests/klipper/`.
- `openspec/specs/printer-behavior/spec.md`, and `openspec/observations/qidi-platform.md` for the field underruns without late-timer output.
- `docs/tools.md` (X/Y step-loss monitor), `docs/klipper.md`, `CHANGELOG.md`.
- Hardware checks need motion on a Max 4 (the lag measurement and a forced block longer than the lead), which someone at the printer has to run.
