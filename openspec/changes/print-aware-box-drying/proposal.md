## Why

A user drying a spool should be able to start a print from another slot without cancelling the drying job, losing its timer, and manually switching to a heater target. Today Valve Oil correctly blocks QIDI's timed drying during prints because its spool turns stall the toolhead and can interrupt homing. Valve Oil already has non-blocking turns for empty slots, but the drying job, heater, and turning policy are separate and users cannot choose which eligible spools turn.

## What Changes

- Give each supported USB Box one printer-owned drying job: requested temperature and duration, effective temperature, remaining time, and selected rotation slots.
- Allow drying before and during a print. Lower the effective temperature when feeding requires it, and wait for measured safe temperature before feeding; do not discard the drying job or its timer.
- Offer static drying or rotation of selected eligible slots. A slot with filament in its feeder or filament path never receives a drying turn, even when selected.
- Apply one material-aware temperature policy to the whole Box, including the materials not used by the print. Show why the effective target is lower or why an operation cannot start.
- Route the supported touchscreen, Fluidd, Valve Oil UI, and console drying commands to that same owner. Replace QIDI's conflicting timed rotation rather than adding another independent drying path.
- Retain safe manual Box heating without starting a timed job. Keep installation and firmware-operation locks intact.

The product reference is Bambu's documented AMS 2 Pro / AMS HT workflow: timed drying, optional rotation of unthreaded spools, print-aware temperature reduction, and cooling before feed. QIDI temperatures, motor timing, and fan behavior must come from QIDI hardware and material evidence, not Bambu constants. Explicit slot selection is an additional Valve Oil requirement, not a claimed Bambu feature.

## Delivery order

0. **Existing rotation switch in the heater dialog:** expose the current preference directly, before and during Heat, without opening Box settings or changing motor behavior. Keep its current scope and distinguish it from timed Dry rotation.
1. **Rotation-slot selection next:** independently usable with existing Heat, the current safe spool scheduler, its own Valve Oil UI controls and acceptance tests. Keep QIDI timed Dry and the print/dry guard unchanged in this stage.
2. **Print-aware drying afterwards:** reuse stage 1 selection while adding the single drying job, material-aware targets, and measured-temperature feed admission.

## Capabilities

### New Capabilities

- `box-drying`: a coherent drying job, print/feed transitions, material limits, status, cancellation, and interruption behavior.

### Modified Capabilities

- `printer-behavior`: replace the blanket drying/printing exclusions for supported managed jobs and extend safe spool rotation with slot selection.

## Impact

- Klipper Box drying command ownership, print-start and load/tool-change paths, heater access, existing spool motion and circulation owners, installer registration and uninstall.
- Valve Oil UI Box controls and status, fake Moonraker fixtures, tests, and documentation. Fluidd controls belong to the separate Fluidd fork; backend compatibility remains required even before its richer controls ship.
- Existing vendor status consumers, including the stock touchscreen; unsupported firmware or RS-485 paths retain their existing protections until independently supported.
- This initial draft contains the proposal, design, requirements, and implementation checklist only. It changes no printer behavior or release version.
