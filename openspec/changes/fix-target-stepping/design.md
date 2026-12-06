# Design

## Stops

For a heater with lowest target `lo` (its range minimum, rounded up and at least 0), highest target `hi`, and step `s`, the stops are 0, `lo`, each multiple of `s` strictly between `lo` and `hi`, and `hi`. When `lo` is 0 it is the same stop as off, so a nozzle with a step of 5 goes from 5 to off. − goes to the largest stop below the target and + to the smallest stop above it, so a target off the grid, such as 66 set by a macro, goes to 65 or 68. + from off goes to the heater's usual start target clamped into `lo`..`hi`, as before.

A heater with no target above off that it accepts (locked by its Box filaments, or `hi` below `lo` or at 0) has no + and its − turns it off. A target above `hi`, as after a Box filament limit drops while the Box heats, goes down to `hi`.

## One function for both screens

`targetSteps(target, range, step, start)` in `ui/src/components/control/heaters.ts` holds the rule. It is pure, takes the `TargetRange` that `targetRange` already computes, and returns `{ down, up }` with null for a button that does nothing, so the Rust VO screen can port it line for line and copy its test cases from `heaters.test.ts`.

## Not changed

The Home Temperatures card sets targets only by typing, so it has no − and +. The Box heater dialog picks from fixed temperatures. The bed soak setup's bed and chamber steppers choose targets for a test run, where the bed can't be off, and keep the generic stepper.
