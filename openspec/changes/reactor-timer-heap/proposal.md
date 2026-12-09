## Why

Klipper's reactor checks every timer each time it wakes to run one, about 70 on a QIDI printer, and copies its timer list whenever code pauses or registers a callback. A performance review estimated that at about 1% of a core while printing on Valve Oil's Klipper. A heap of due times avoids the scan, but the review's prototype changed the order timers run in. A pause until now resumed ahead of other timers already due, which undoes the toolhead's yield against starving other tasks and Valve Oil's print-file yield, and its check compared sorted logs, so it couldn't see that.

## What Changes

- Valve Oil's Klipper keeps its timers' due times in a heap and runs only the timers that are due, in the order Klipper's scan of every timer ran them, and wakes at the times that scan chose.
- The reactor's list of registered timers stays as it was, for `vo_klipper_health`.
- A test runs Klipper's previous timer code and the heap side by side on scripted and randomized timers and compares, unsorted, every timer run, resume of paused code, and wake time.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: Valve Oil's Klipper keeps Klipper's timer order.

## Impact

- Valve Oil's Klipper: `klippy/reactor.py`.
- `installer/tests/klipper/test_reactor_timers.py`.
- QIDI's Klipper is unchanged.
