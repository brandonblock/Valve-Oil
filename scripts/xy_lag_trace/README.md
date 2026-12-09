# X/Y lag tracer

`dev_xy_lag_trace.py` is a Klipper module that measures how far the Max 4's closed-loop X/Y motors lag their commanded position while moving, times how soon steps go out when the step lead is short, and can hold Klipper's main loop on purpose to force a step underrun. It loads on every printer, and the lag trace needs the Max 4. It's for development only, and the installer never ships it. It sends the motor drivers only the position-error query the step-loss monitor uses.

```sh
scripts/xy_lag_trace/xy_lag_trace.sh install qidi@<printer-ip>   # copy the module, restart Klipper
# run the trace or the block test on the printer
scripts/xy_lag_trace/xy_lag_trace.sh fetch qidi@<printer-ip>     # copy the log to vo-local/xy-lag-trace/
scripts/xy_lag_trace/xy_lag_trace.sh remove qidi@<printer-ip>    # delete the module, restart Klipper
```

`install` and `remove` restart the Klipper service, so X/Y/Z end up unhomed, and the restart puts back any velocity limits a test changed. They refuse while a print is running or paused. Installing the package deletes the tracer's config file, so run `install` again after it.

## Lag trace

This sets how soon the step-loss monitor re-reads a motor (archived OpenSpec change `2026-12-07-harden-xy-against-step-underruns`, design.md, "`CONFIRM_GAP` comes from a lag trace").

1. Turn the step-loss monitor off with `SAVE_VARIABLE VARIABLE=vo_step_loss_monitor VALUE=0`, since its reads and the tracer's can't be told apart.
2. Print or run `xy_lag_moves.gcode`. It homes, starts the trace, moves X, Y, and both diagonals at 5,000, 10,000, 20,000, and 30,000 mm/s² up to 565 mm/s in the middle of the bed (X 100–300, Y 100–300, Z 20), stops the trace, and homes X and Y again.
3. The console shows each motor's largest deviation from its position at rest, per acceleration, against the monitor's 768-count slip threshold. `klippy.log` has the final home's `home found the toolhead at` lines. If either is more than about 0.1 mm off, a motor slipped during the trace and its reads aren't lag.
4. Turn the monitor back on with `SAVE_VARIABLE VARIABLE=vo_step_loss_monitor VALUE=1`.

Each line of `~/printer_data/logs/dev_xy_lag_trace.log` after `start` is one read: the motor, its position error, the deviation from its baseline in counts (1024 counts are one step cycle, 0.78 mm of belt), the toolhead's velocity and acceleration when the read was sent, and how long the reply took.

## Forcing a step underrun

`DEV_BLOCK_LOOP SECONDS=<s> AFTER=<s>` holds Klipper's main loop for `SECONDS` (at most 5), `AFTER` seconds from now. `DEV_BLOCK_LOOP SECONDS=<s> HZ=<hz>` holds it once the next resonance test reaches `HZ` on the toolhead. Run it just before `SHAPER_CALIBRATE`, which holds the G-code queue while it runs:

```gcode
DEV_BLOCK_LOOP SECONDS=2.5 HZ=100
SHAPER_CALIBRATE AXIS=X
```

Valve Oil's Klipper keeps about 2 s of steps queued, so a block shorter than that should leave motion unbroken, and a longer one should end in a step underrun that the console reports. On the Max 4 the jolt after it can slip the X/Y motors, as in issue #454.

## Timing catch-ups

With the tracer installed on Valve Oil's Klipper, on any printer, `klippy.log` gets a line for each catch-up, the step generation that tops up a short step lead at each motion start and after a block:

```
dev_xy_lag_trace: catch-up: first steps due in 250 ms, sent after 41.2 ms (to +0.700 s), all sent after 183.0 ms (to +2.200 s), 209 ms to spare
```

"Sent" is when the steps reached Klipper's serial queue, timed from the start of the catch-up. "To spare" is how long before the first steps were due they went out; a negative one means they ran late. A catch-up made in one call shows the same time twice.
