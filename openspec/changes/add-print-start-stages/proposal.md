## Why

During a print start VO UI's print card shows only **Now printing** at 0% until the start ends, often for ten minutes or more of heating, loading, cleaning, leveling, and meshing. The approved VO screen design (`add-vo-screen`, task 3.2) lists the start's stages with the current one marked, and anything the VO screen shows VO UI shows too. QIDI's `print_stats_manager` sub status can't carry it. In `print_start` it takes only `tool_head_reset`, `change_filament`, `flush_filament`, `clear_nozzle`, `wait_bed_temp`, `wait_chamber_temp`, `z_tilt_adjust`, and `auto_bed_adjust`, and refuses everything else with a console line. Homing, the staggered heating waits, the Z home after leveling, heating the nozzle for the first layer, and the prime line go unreported or under another stage, and nothing says what comes next.

## What Changes

- Valve Oil's print start reports its stages in a status Valve Oil UI reads: every stage of this start in order, the current one, the targets of the heating stages, the Box slot it loads, and the saved mesh it uses. The order follows what the start does on each printer: Box loads, filament kept loaded, staggered heating, a chamber, and the leveling and Z home on the Max 4 and Plus 5.
- The start G-code of both slicer packs reports the prime line and the end of the start.
- The stages clear when the start ends, is cancelled, or fails, and stay through a pause during the start.
- VO UI's print card lists the stages while the start runs, in place of the progress, in VO UI's look and in en, es, and ru.
- No point count during leveling. The mockup's "Point 3 of 9" isn't a real value. Leveling probes 2 points a pass on the Max 4 and Plus 5 and repeats until within tolerance, up to 5 passes, so the total isn't known in advance, and counting points would mean following probing inside QIDI's and Valve Oil's Klipper, which differ.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: the print start reports its stages.
- `valve-oil-home-controls`: Home's print card shows the start's stages.

## Impact

- `installer/klipper/`: the `vo_start_stages` module, the plan macro, and stage reports in the start macros.
- `orcaslicer_gcode/` and `qidistudio_gcode/` start G-code, the start-print path contracts and their generated views.
- `installer/tests/`: G-code flow and Klipper module tests.
- `ui/`: the print card, its strings, tests, and the fake Moonraker.
- `docs/print-start.md` and `CHANGELOG.md`.
