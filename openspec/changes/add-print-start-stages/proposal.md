## Why

During a print start VO UI's print card shows only **Now printing** at 0% until the start ends, often for ten minutes or more of heating, loading, cleaning, leveling, and meshing. The approved VO screen design (`add-vo-screen`, task 3.2) lists the start's stages with the current one marked, and anything the VO screen shows VO UI shows too. QIDI's `print_stats_manager` sub status can't carry it. In `print_start` it takes only `tool_head_reset`, `change_filament`, `flush_filament`, `clear_nozzle`, `wait_bed_temp`, `wait_chamber_temp`, `z_tilt_adjust`, and `auto_bed_adjust`, and refuses everything else with a console line. Homing, the staggered heating waits, the Z home after leveling, and the prime line go unreported or under another stage, and nothing says what comes next. Valve Oil's homing and QIDI's M109 and mesh macros set refused values on every start, so every start also prints lines such as `Sub status 'homing' not valid for main status 'print_start'`.

## What Changes

- Valve Oil's print start reports its stages in a status Valve Oil UI reads: every stage of this start in order, the current one, the targets of the heating stages, the Box slot it loads, and the saved mesh it uses. The order follows what the start does on each printer: Box loads, filament kept loaded, staggered heating, a chamber, and the leveling and Z home on the Max 4 and Plus 5.
- Everything is reported from Valve Oil's Klipper macros and modules, so it works with the start G-code already shipped and files already sliced. Operators re-import and re-slice nothing.
- Heating the nozzle for the first layer and the prime line are one last stage, because Klipper can't tell the start G-code's `M109` from the line after it.
- The stages clear when the start ends, at the prime line's existing `_VO_PRIME_RETRACT` or when the start G-code sets the print going, when it is cancelled or fails, and stay through a pause during the start.
- During a start, a sub status QIDI would refuse becomes QIDI's value for the same step, or is left out where QIDI has none, so the console lines stop.
- VO UI's print card lists the stages while the start runs, in place of the progress, in VO UI's look and in en, es, and ru.
- No point count during leveling. The mockup's "Point 3 of 9" isn't a real value. Leveling probes 2 points a pass on the Max 4 and Plus 5 and repeats until within tolerance, up to 5 passes, so the total isn't known in advance, and counting points would mean following probing inside QIDI's and Valve Oil's Klipper, which differ.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: the print start reports its stages, and QIDI's start sub status gets only values QIDI takes.
- `valve-oil-home-controls`: Home's print card shows the start's stages.

## Impact

- `installer/klipper/`: the `vo_start_stages` module, the plan macro, stage reports in the start macros, and an event from `vo_prime_handoff`.
- The start-print path contracts and their generated views. The slicer packs don't change.
- `installer/tests/`: G-code flow and Klipper module tests.
- `ui/`: the print card, its strings, tests, and the fake Moonraker.
- `docs/print-start.md` and `CHANGELOG.md`.
