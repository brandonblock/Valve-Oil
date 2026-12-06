# Tasks

## 1. Stepping

- [x] 1.1 Add `targetSteps` to `ui/src/components/control/heaters.ts` with unit tests for chamber 30–68 from 65, 68, 66, 30, and off, nozzle 0–350 from 345, 5, and off, 33–68 from 33, a step of 1, a target above a Box filament limit, and a locked heater.
- [x] 1.2 Make `TargetStepper` take − and + from `targetSteps` and disable a button with nowhere to go, which covers the Tune panel's heaters, Control's heaters and Box heaters, and Control's temperature fans.

## 2. Checks

- [x] 2.1 Run Valve Oil UI's lint, type check, and tests, `python3 scripts/check_changed.py`, and `openspec validate --all --strict`.
- [x] 2.2 Add the change to the unreleased version in `CHANGELOG.md`.
