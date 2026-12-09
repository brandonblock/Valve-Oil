## Why

The VO screen can't extrude or retract filament, so purging after a load, pushing out a color, or pulling filament back before an unload needs Valve Oil UI or the console. VO UI's toolhead card has an Extrude section that does it.

## What Changes

- Control's Move tab gets an Extruder column beside Bed, VO UI's Extrude section at touch size: the nozzle's temperature, Retract, VO UI's lengths (5, 10, 25, and 50 mm), Extrude, and the speed in mm/s, which opens a keypad.
- It sends VO UI's extrude command and follows VO UI's guards. Retract and Extrude are disabled while a print runs or while Klipper says the extruder is too cold, with VO UI's "Heat to {min} °C" line, and work while a print is paused.
- It offers no tool and checks nothing about what feeds the nozzle. It runs the extruder whether nothing, the external spool, or a Box slot is loaded.
- Move's Step, X and Y pad, and Bed columns narrow to make room. Moves and homing don't change.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-screen`: extruding and retracting from Control's Move tab.

## Impact

- `rust/crates/vo-screen/`: Control's Move tab, Control's keypad, the extrude command in `src/data/control.rs`, Move's fixtures, and the committed `vo-services` build.
- `ui/dev/vo-screen/extrude.tsx`: the approved mockup (`#control-move-extrude`, `#control-move-extrude-cold`).
- `docs/vo-screen.md` and `CHANGELOG.md`.
