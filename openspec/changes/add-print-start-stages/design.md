## Context

Prints start from VO UI, a slicer upload, Fluidd, or QIDI's touchscreen, and every one runs the same start G-code and macros, so the stages have to come from Klipper. QIDI's `print_stats_manager` sub status is the only report there today, and it is too coarse (see the proposal). Valve Oil's own macros already call `SET_PRINT_SUB_STATUS` with `homing`, `bed_heating`, `chamber_heating`, `extruder_heating`, and `meshing` during a start, which QIDI's list refuses with `Sub status '<name>' not valid for main status 'print_start'` on the console. This change leaves those calls as they are.

## Goals / Non-Goals

**Goals:**
- The stages of this start, in the order it runs them, known ahead so VO UI can show what comes next.
- Nothing added to the print's critical path that could stall it.
- Cleared however the start ends.

**Non-Goals:**
- A point count while leveling or meshing.
- Changing QIDI's sub status or what QIDI's touchscreen shows.

## Decisions

### A small module, not a G-code variable

`vo_start_stages` registers `_VO_START_STAGE` and publishes `stages`, `current`, and `details`. A `gcode_macro` variable set by `SET_GCODE_VARIABLE` could hold the list, but it can't clear itself when a start fails or Klipper shuts down, and a macro can't see either. The module listens to QIDI's `print_stats_manager:main_stats_changed`, `print_stats:printer_stats_changed`, and `klippy:shutdown`, and checks the print state when its status is read. A report is a few list operations and a log line; it reads no other object's status and waits for nothing. Its status changes only when a report comes, so Klipper's status pass skips it otherwise.

### Planned, then reported

`_VO_START_STAGE PLAN=...` sets the stages still to come, and `STAGE=` marks one current. A plan keeps what is done and current, so a heating stage done before homing isn't planned again. A stage further down the list drops the planned ones it passes, since they didn't run, and a stage nobody planned goes in where it runs. `_VO_START_PLAN` builds the plan from the branch, the heating targets, and whether the printer levels, so both callers plan the same way. Print start's homing plans first, with the filament prep's branch guessed from `enable_box`, Box availability, and kept filament, so the whole list shows while the bed heats and the printer homes. The filament prep plans again with the branch it takes.

### The prime line and the end come from the start G-code

The filament prep ends with heating the nozzle, which the start G-code finishes with `M109` at the prime line. Klipper reports nothing when `M109` returns, so the start G-code reports the prime line after it, and `DONE=1` before `SET_PRINT_MAIN_STATUS MAIN_STATUS=printing`. With start G-code imported before this change, heating the nozzle stays current through the prime line, and the main status change to `printing` clears the list.

### Clearing

The list clears on `DONE`, when QIDI's main status leaves `print_start` for anything but `pausing`, when the print stops, when a new start begins, and on shutdown. A pause during the start, such as a Box load that fails, keeps the list. QIDI's resume sets the main status to `printing` while the start carries on, which is why the start G-code reports the end itself.

## Risks / Trade-offs

- The homing plan's guess at the filament prep's branch can be wrong, for example when the start tool has no Box slot. The prep's plan corrects it as the prep begins.
- A command error typed into the console during the start sets QIDI's main status to `ready`, which clears the list. Later stages still report and show from there.
