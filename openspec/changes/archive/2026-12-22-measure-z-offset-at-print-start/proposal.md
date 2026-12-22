# Proposal

## Why

Operators keep asking the maintainer for a printer that finds its own Z offset. Today they set it by eye on the first layer, and it changes with the nozzle, the plate, and the temperature. The nozzle probes the bed at 140 °C and prints far hotter, and the only correction for that is QIDI's fixed formula in the start G-code, from 0.014 mm at 220 °C to 0.071 mm at 300 °C, with none on the Q2.

The nozzle's load cell can measure this. The probe repeats to a 1.0 µm standard deviation on the Plus 5 and 2.2 µm on the Smart 5 (`openspec/observations/qidi-platform.md`), far finer than the 10-50 µm steps operators adjust by. [Automm3AdaptivePA](https://github.com/Buddman69/Automm3AdaptivePA), linked in #729, mentions a hot Z offset tool built on the same idea. That tool is unpublished and its author says it has never run hot, so this design is Valve Oil's own. On the Plus 5, test lines in PLA and PETG measured within 0.010 mm of the offset the operator already prints with (design.md, Printer runs).

## What Changes

- A new setting, off by default, measures the Z offset at the start of every print. After the bed mesh, the printer draws a test line of the print's own filament at the first layer's temperature, away from the print, that starts high and comes slowly down toward the plate. It cools the nozzle back to the probing temperature, wipes it, and touches the plate and several points along the line with the load cell. Comparing the heights it asked for with the ones it got gives the offset that puts the nozzle at the height the slicer asked for.
- It works with every nozzle size QIDI sells for these printers, each with a test line drawn to suit it.
- The test line is separate from the prime line, which still primes the nozzle right before the print.
- A Z adjustment made during a measured print is kept as the operator's own preference and added to every later measurement. The saved Z offset used without the measurement stays as it was, so turning the setting off prints as before.
- A measurement that can't be trusted is never used. Print start pauses before the prime line and says why, and resuming prints with the saved Z offset. A second setting, on by default, turns the pause off, and the print then goes on with the saved offset by itself.
- A console command runs the same measurement between prints and reports the result without applying it.
- Valve Oil UI and the VO screen get the setting, and the start's stages show the measurement while it runs.
- Nothing changes in the slicer. The print start's filament prep, which Valve Oil's start G-code already calls, runs the measurement, and Klipper reads the rest from the print file, so files already sliced are measured too.

### Left out

- Prints with QIDI's start G-code, since new features come with Valve Oil's own.
- A separate offset for each filament of a multi-filament print. The first filament's measurement applies to the whole print, as QIDI's temperature formula does.
- Reusing one measurement across prints. The logged results will show whether it varies enough between prints to need measuring each time.
- A softer touch or fitting the force curve. The stock touch was good enough in the printer runs.
- Pressure advance and maximum flow (#729).

## Capabilities

### New Capabilities

None. The Z offset belongs to existing specs.

### Modified Capabilities

- `bed-probe-and-diagnostics`: adds measuring the Z offset, when a measurement isn't used, the pause when it isn't, the operator's adjustment to it, the command that reports one, and the setting in both UIs.
- `pause-cancel-and-resume`: a pause for the Z offset has a reason of its own.
- `print-start`: the start's stages include the measurement.
- `motion-and-hardware`: the offset saved at a print's end leaves the saved Z offset alone when the print's was measured.

## Impact

- `installer/klipper/`: a new module and its macro file, `macros/offset.cfg`, and the print start's stages and filament prep in `macros/`.
- `openspec/contracts/gcode-paths/` for start print and print offset.
- `ui/` and `rust/crates/vo-screen/` settings and translations.
- `docs/print-start.md`, `docs/settings.md`, and `CHANGELOG.md`.
- A measured print start takes longer by one cool-down to the probing temperature, the touches, and one heat-up.
