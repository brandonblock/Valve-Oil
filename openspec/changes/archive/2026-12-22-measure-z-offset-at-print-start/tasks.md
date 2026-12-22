# Tasks

## 1. The measurement

- [x] 1.1 Add the calculation to a new `vo_measure_z_offset` module: the gap error from touches before and after, and each reason a measurement isn't used. Verify with unit tests on the touches from the Plus 5's PLA and PETG runs, and on made-up missing, lifted, uneven, and drifting lines.
- [x] 1.2 Add a line recipe for each nozzle size, 0.2, 0.4, 0.6, and 0.8 mm, the 0.4 mm one checked on a printer and the others scaled from it, and say in the docs that only 0.4 mm has been checked. Verify the 0.4 mm recipe with the calculation's tests on the module's own runs.
- [x] 1.3 Add the choice of the test line's spot from the first layer's bounds, in front of the prime line when there's room, clear of the prime line, the cutter, and the chute's approach, on every printer. Verify with tests at each printer's limits, including a print that leaves no room.
- [x] 1.4 Add the drawing, cooling, wipe, and touches, waiting for queued moves before each touch so the load cell is zeroed off the plate. Verify in the G-code flow tests on every printer.
- [x] 1.5 Keep the print going on the saved offset after a command error, with the nozzle lifted, and stop before the next touch on a cancel. Verify with flow tests that fail a probe, a move, and a heater wait, and that cancel partway.

## 2. Print start and end

- [x] 2.1 Apply the measured offset plus the operator's adjustment, less the temperature compensation in effect. Verify with tests with and without compensation.
- [x] 2.2 Save the operator's adjustment on its own at the print's end, and leave `z_offset` alone, also after a power-loss resume. Update the print offset contract. Verify with tests for a finished, cancelled, and resumed print, and a print file that adjusts Z.
- [x] 2.3 Run the measurement at each end of the filament prep, after the saved offset is applied, and read the nozzle size, the compensation, and the first layer's bounds from the print file, with no change to the slicer G-code. Update the start print contracts and generated views. Verify with `scripts/check_gcode_paths.py`, with flow tests for a Box load, kept filament, and an external spool, and with tests of the file reader.
- [x] 2.4 Report the measurement as a start stage, with its name in both UIs. Verify with the start stage tests for a measured, a skipped, and an unmeasured start.
- [x] 2.5 Pause at the end of the filament prep when the measurement isn't used, unless `vo_measure_z_offset_pause` is 0, and continue with the saved offset on resume. Verify with flow tests on every printer for each way the filament gets ready, QIDI's resume commands, a cancel, an adjustment during the pause, and a retried Box load.

## 3. Command and setting

- [x] 3.1 Add `VO_MEASURE_Z_OFFSET`, refuse it in `print_guard.py` during a print, hold the installer lock while it runs, and turn the heaters off after it. Verify with tests for each refusal and for a failed run.
- [x] 3.2 Add the settings to Settings → Printer in Valve Oil UI and on the VO screen, with translations. Verify with both UIs' settings tests.

## 4. Docs

- [x] 4.1 Describe the setting in `docs/print-start.md` next to Z offset, including the test line, the extra time, setting the right nozzle size in the slicer, and adjusting a measured print. Add the command and setting to `docs/settings.md`. Verify with the docs checks.
- [x] 4.2 Add the `CHANGELOG.md` line, saying files already sliced work. Verify with the changelog check.

## 5. Whole change

- [x] 5.1 Run `python3 scripts/check_changed.py` and verify it passes.
