## ADDED Requirements

### Requirement: G28 with several X/Y axes homes each
On Valve Oil's Klipper, a CoreXY `G28` that names several axes SHALL home each of them in turn, X, then Y, then Z, as upstream Klipper does. QIDI's Z homing retries SHALL apply to Z only. QIDI's Klipper keeps its own behavior, where only the last axis given homes.

#### Scenario: G28 X Y
- **WHEN** `G28 X Y` runs on Valve Oil's Klipper on a CoreXY printer, with no homing macro splitting the axes
- **THEN** X homes, then Y homes, and both are marked homed

#### Scenario: Z homing retry
- **WHEN** a `G28` that includes Z fails with no trigger on the Z endstop
- **THEN** Z homing is retried up to QIDI's five times, and the other axes home once as before
