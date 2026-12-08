## Why

Drying filament in a QIDI Box and printing are two modes the operator has to manage. To print while a Box dries, they stop drying, set the Box heater by hand, and lose the drying timer. Valve Oil refuses a print start while a Box dries because QIDI's drying turns every slot with `RUN_STEPPER` and `G4 P5000`, which stalls a print and once shut Klipper down in the middle of print start's Z homing. Valve Oil already turns empty slots' spools during a print without touching the toolhead's queue, so the only thing drying adds over Box heat is a timer.

## What Changes

- Drying becomes Box heat with a timer. QIDI's drying commands set the Box heater target and turn it off once the time has run. QIDI's own drying timer and its slot turns never run.
- The printer reports each Box's time left, so the VO UI, the VO screen, and Fluidd show the same timer, including for a dry started on QIDI's screen.
- A print starts while a Box dries, and drying starts during a print. The drying guard goes away.
- Every empty slot of a heated Box turns its spool, always. The `vo_box_spool_roll` switch goes away.
- The VO UI and the VO screen offer one Heat form with an optional time after which the heat turns off, under the Heat limit they already apply. The VO UI's own record of drying times goes away.

Not part of this change: a material temperature ceiling for drying, feed temperature checks, and choosing which slots turn. The Heat limit stays as it is.

This change started as krolbot's print-aware drying proposal, after Bambu's AMS drying workflow.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: timed QIDI Box heat replaces QIDI's drying and the drying guard, and spool turning while a Box heats no longer has a switch.

## Impact

- Klipper modules in `installer/klipper/`: a timed Box heat module replaces `box_dry_guard`, `box_spool_roll` loses its switch, and `print_guard` keeps the installer lock on drying starts. Installer operations, upgrade removal of the guard, and tests.
- VO UI and VO screen heater controls, Box settings, translations, fake Moonraker, and fixtures.
- The Fluidd fork's Box settings and Box card, through a fork release and a new pin in `installer/package.yaml`.
- `docs/qidi-box.md`, the QIDI Box observations, the version, and `CHANGELOG.md`.
