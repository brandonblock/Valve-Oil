## Context

Prints start from VO UI, a slicer upload, Fluidd, or QIDI's touchscreen, and every one runs the same start G-code and macros, so the stages have to come from Klipper. The operator ruled out new start G-code, so everything comes from the macros and modules Valve Oil already installs and works with files already sliced. QIDI's `print_stats_manager` sub status is the only report there today, and it is too coarse (see the proposal).

## Goals / Non-Goals

**Goals:**
- The stages of this start, in the order it runs them, known ahead so VO UI can show what comes next.
- Nothing added to the print's critical path that could stall it.
- Cleared however the start ends, with the start G-code already shipped.
- No sub status QIDI refuses during a start.

**Non-Goals:**
- A point count while leveling or meshing.
- Changing what QIDI's touchscreen shows, beyond the values it already knows.

## Decisions

### A small module, not a G-code variable

`vo_start_stages` registers `_VO_START_STAGE` and publishes `stages`, `current`, and `details`. A `gcode_macro` variable set by `SET_GCODE_VARIABLE` could hold the list, but it can't clear itself when a start fails or Klipper shuts down, and a macro can't see either. The module listens to QIDI's `print_stats_manager:main_stats_changed`, `print_stats:printer_stats_changed`, `klippy:shutdown`, and `vo_prime_handoff:retract`, and checks the print state and layer when its status is read. A report is a few list operations and a log line; it reads no other object's status and waits for nothing. Its status changes only when a report comes, so Klipper's status pass skips it otherwise.

### Planned, then reported

`_VO_START_STAGE PLAN=...` sets the stages still to come, and `STAGE=` marks one current. A plan keeps what is done and current, so a heating stage done before homing isn't planned again. A stage further down the list drops the planned ones it passes, since they didn't run, and a stage nobody planned goes in where it runs. `_VO_START_PLAN` builds the plan from the branch, the heating targets, and whether the printer levels, so both callers plan the same way. Print start's homing plans first, with the filament prep's branch guessed from `enable_box`, Box availability, and kept filament, so the whole list shows while the bed heats and the printer homes. The filament prep plans again with the branch it takes.

### Heating for the first layer and the prime line are one stage

The filament prep ends with the last stage, `prime`. After it the shipped start G-code moves to the prime start, waits with `M109` for the first layer's temperature, and draws the line. The `M109` is QIDI's stock macro, and nothing Valve Oil installs runs when it returns, so Klipper can't tell the wait from the line without new start G-code or a hook on every move. The stage covers both and carries the first layer's temperature.

### Where the start ends

The shipped start G-code calls `_VO_PRIME_RETRACT` at the end of the prime line, and `vo_prime_handoff` now sends `vo_prime_handoff:retract` when it runs, which clears the list. QIDI's main status leaving `print_start` for anything but `pausing` also clears it: `printing` at the start G-code's end, `cancelling`, or `ready` after any command error. A pause during the start, such as a Box load that fails, keeps the list. QIDI's resume then sets the main status to `printing` while the start carries on, so that change doesn't end the list, and the start G-code's own change to `printing` later is no change at all, which is why the prime line's retract ends it. For start G-code without `_VO_PRIME_RETRACT`, the print's first layer (`print_stats.info.current_layer` from 1) ends it. The print stopping, a new start, and a shutdown end it too.

### QIDI's start sub status

The module wraps QIDI's `SET_PRINT_SUB_STATUS`. While QIDI's main status has a list of sub statuses, which only `print_start` has, a value not on it becomes QIDI's value for the same step (`homing` to `tool_head_reset`, `bed_heating` to `wait_bed_temp`, `chamber_heating` to `wait_chamber_temp`, `meshing` to `auto_bed_adjust`) or is left out (`extruder_heating`, from QIDI's `M109`). Outside a start the command reaches QIDI unchanged. The refused values never reached QIDI's status in a start, so nothing that reads it, QIDI's touchscreen included, ever saw them, and Valve Oil reads only runout values (`vo_box_runout_continue`) and logs the status in `offset.cfg`. Wrapping the one command covers QIDI's own stock macros without patching QIDI's config. The staggered heating macros, which only run in a start, now set QIDI's values directly.

## Risks / Trade-offs

- The homing plan's guess at the filament prep's branch can be wrong, for example when the start tool has no Box slot. The prep's plan corrects it as the prep begins.
- A command error typed into the console during the start sets QIDI's main status to `ready`, which clears the list. Later stages still report and show from there.
- `_VO_PRIME_RETRACT` runs when the G-code is read, about 2 seconds of moves ahead of the nozzle, so the list ends shortly before the prime line does.
