## Context

Control's Move tab (`rust/crates/vo-screen/src/screens/control.rs`) has Step, the X and Y pad, and Bed in three columns between the X/Y/Z tiles and the Home row. VO UI's Extrude section is in its toolhead card (`ui/src/components/home-deck/ToolheadCard.tsx`, `ExtrudeBody`). It shows Box tool buttons, Retract, the lengths 5, 10, 25, and 50 mm, which the browser remembers, Extrude, and a speed field that starts at 5 mm/s. It sends `extrudeGcode` (`ui/src/components/control/gcode.ts`). Its buttons are disabled while `print_stats.state` is `printing`, while `extruder.can_extrude` is false, or while the speed is 0. They work while a print is paused. The VO screen already subscribes `extruder` in full and keeps `configfile.settings.extruder`, so `can_extrude` and `min_extrude_temp` are available without a new subscription.

The approved mockups are `#control-move-extrude`, `#control-move-extrude-cold`, and `#control-move-extrude-unhomed` in `ui/dev/vo-screen/extrude.tsx`.

## Goals / Non-Goals

**Goals:**
- VO UI's Extrude section on Move, with VO UI's command and guards, built from the mockups.

**Non-Goals:**
- Box tool buttons. The operator chose to run the extruder whatever feeds it. Loading a slot stays on the Box tab.
- Heating from Move. The cold line points to Temperatures, as VO UI's points to its heaters.
- Changing VO UI.

## Decisions

**Layout.** Move's middle row becomes four columns, Step 96, the pad, Bed 112, and Extruder 176 CSS px. The pad keeps its 68 px buttons. The Extruder column holds a row with the section label and the nozzle's temperature, then Retract, the four lengths as a segmented control, Extrude (primary), and "mm at [speed] mm/s". When it's cold, the temperature shows in VO UI's blue with a snowflake, Retract and Extrude are drawn disabled, and the last row says "Heat to {min_extrude_temp} °C" in place of the speed. It's disabled rather than hidden because VO UI's section does that. The Box rule to hide actions covers slot actions, not this.

**No homing moves to the Home row, beside Motors off.** The narrower pad leaves no room for the switch in its corner. A button in the pad's empty corner cell clipped its label, so it moves to the Home row at Motors off's size, and Home's X, Y, and Z buttons narrow to 64 and All to 96 to fit both. It shows while an axis isn't homed, as now, and reads Unhomed while on, when Motors off hides as it does today. Its behavior doesn't change.

**Command.** `data::control::extrude_gcode(amount, rate, client_macro)` ports `extrudeGcode`. It uses `_CLIENT_LINEAR_MOVE E=… F=…` when the printer has the macro, and otherwise `SAVE_GCODE_STATE NAME=_ui_retract` / `M83` / `G1 E… F…` / `RESTORE_GCODE_STATE`, with numbers formatted as `move_gcode` formats them. Its test copies VO UI's `extrudeGcode` cases from `gcode.test.ts`.

**Guards.** Retract and Extrude act only when `print_stats.state` isn't `printing`, `extruder.can_extrude` is true, and the speed is above 0. They are VO UI's guards exactly, so a paused print can extrude. `act` refuses outside these, as it does for jogs, so a tap on a disabled button sends nothing. The minimum shown comes from `min_extrude_temp`, defaulting to 170 as VO UI's does.

**Length and speed live in `ControlView`.** The length (10 by default) and speed (5 by default) are kept for as long as the VO screen runs, as Move's step is. VO UI keeps its length per browser and its speed per page load. Neither is printer state, so the two UIs don't share them.

**Speed keypad.** Touching the speed opens Control's keypad titled "Extrude speed", without its Off key, taking whole numbers from 1 to 999 mm/s. `KeypadLook` gets a flag that leaves the Off cell empty. The heater keypads keep it. Klipper caps an extrude-only move at `max_extrude_only_velocity`, so a high speed runs at that cap. It isn't refused.

## Risks / Trade-offs

- [No homing is farther from the buttons it turns red] → It still sits on Move, and the red buttons show it's on.
- [Home's X, Y, Z, and All buttons narrow] → They stay at the 52 px height and above the width the other screens' buttons use, and the Smart 5's smaller glass is checked with the render.
- [The keypad takes whole numbers, while VO UI's field takes decimals such as 0.5 mm/s] → Below 1 mm/s is rarely useful, and VO UI still offers it.
- [A long extrude from a Box slot may draw down the Box's buffer] → Out of scope. The operator expects QIDI's Box to feed again, and the VO screen sends no Box command.
