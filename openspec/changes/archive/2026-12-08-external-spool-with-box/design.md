# Design

## Context

- `OPTIMIZED_START_PRINT_FILAMENT_PREP` (`installer/klipper/macros/filament.cfg`) already has an external-spool path. When the start tool's `value_t<n>` names a slot on no connected Box, such as `slot16`, it saves `enable_box` 0 and `vo_box_off_for_external_tool` 1 and prepares without `BOX_PRINT_START`. `OPTIMIZED_END_NOZZLE_COOLDOWN_START` turns the Box back on at a normal end, and `offset.cfg`'s `SAVE_VARIABLE` wrapper clears the flag when any client sets `enable_box` meanwhile.
- The state "toolhead sensor detects filament, Box hub sensor clear" is already treated as the external spool's filament by `UNLOAD_FILAMENT_CONTROL SLOT=16` (requirement "External spool unload with a QIDI Box attached") and by VO UI's `externalAtToolhead` in `ui/src/state/box-model.ts`. `box_extras.b_endstop_state` reads 0 with filament at the hub and 1 without (`openspec/observations/qidi-box/hardware-and-protocols.md`).
- Prep knows only the start tool. It doesn't know how many filaments the print uses.
- No Valve Oil client shows Klipper `action:prompt` dialogs. A paused print is something every client already shows and can resume or cancel.
- VO's `RESUME` (`filament.cfg`) sends a paused print with `enable_box` 1 to QIDI's Box resume (`TRY_RESUME_PRINT`), which cuts and loads.
- VO UI's print dialog and the VO screen's print setup save `enable_box` through their Use QIDI Box switch, and write `value_t<n>` for the chosen Box slots. VO UI's Box settings dialog also lists `enable_box`.

## Goals / Non-Goals

**Goals:**
- Decide external-vs-Box before any Box motion, from sensors print start already reads.
- Keep one-print choices one-print. Only the Box card switch changes Use QIDI Box for later prints.
- Reuse the existing external-tool start and end paths, so the Box comes back on the same way in every case.

**Non-Goals:**
- Loading a Box slot after the external spool's filament is found at the toolhead. That needs the external filament pulled out and the hub tube put back by hand, which print start can't check.
- Mixing the external spool and Box slots in one print.
- The Fluidd fork's print dialog, QIDI's touchscreen, and OrcaSlicer's own dialog.

## Decisions

### Detection lives in prep and reuses the external-tool path
Prep computes `external_loaded = box_on and box_available and usb_adapter and filament_present and hub_clear`, with `hub_clear` true only when `box_extras.b_endstop_state` is 1. That's the same test the external spool unload uses. For a print with one filament it takes the existing `external_tool` branch with its own console line. The end-of-print restore then needs no change.
- *Alternative:* a new saved flag for "detected" external prints. Rejected because it would duplicate the restore logic and its interaction with clients that set `enable_box`.

### The start G-code says whether the print changes filament
`OPTIMIZED_START_PRINT_FILAMENT_PREP` gains `TOOLCHANGES=<n>`. Valve Oil's OrcaSlicer start G-code passes `[total_toolchanges]`, which OrcaSlicer sets before the start G-code and counts without a wipe tower since 2.4.0 (OrcaSlicer #13895). `0` means one filament. QIDI Studio sets `total_toolchanges` from the wipe tower alone, so it reads `0` for a multi-filament print without one, and it has no `is_extruder_used`. Its pack passes nothing. When the parameter is missing, prep asks, as for several filaments.
- *Alternative:* count `is_extruder_used` entries. Rejected because OrcaSlicer's template language has no loop to count them, and QIDI Studio lacks the variable.
- *Alternative:* a Klipper extra reads `; total filament change = N` from the file. Rejected because OrcaSlicer writes that line in the footer and only when N > 0, so the extra would have to read the end of every print file at start.

### The question is a pause with a pending flag
For several or unknown filaments, prep sets `variable_pending` on a new `_VO_START_SPOOL_CHOICE` macro, saves its own parameters there, logs the question with `M118`, runs `PAUSE`, and returns without Box motion. The file stops after that line, as for any pause from a file macro. VO's `RESUME` checks the pending flag before anything else. When it's set, `RESUME` clears it and reruns prep with the saved parameters and `SOURCE=EXTERNAL`, which saves `enable_box` 0 and `vo_box_off_for_external_tool` 1 and takes the clean path. It then saves the G-code state as Klipper's `PAUSE_STATE` and resumes through Klipper's base resume, so the start G-code carries on from where prep left the toolhead. QIDI's `RESUME_PRINT` isn't used, because it purges at the chute and the Smart 5's moves behind the rear window. "Print from the external spool" in VO UI and the VO screen sends `RESUME`. "Cancel print" sends the normal cancel. Cancel, error, and Klipper restart clear the flag.
- *Alternative:* a blocking wait inside prep. Rejected because the macro would hold the G-code mutex, so no client's answer could reach Klipper.
- *Alternative:* an `action:prompt` dialog. Rejected because no Valve Oil client renders it, and QIDI's screen and plain Fluidd wouldn't show it either. A pause they all already handle.
- *Alternative:* "Load from the Box" as the second choice. Replaced by Cancel. The Box can't load while the external filament sits in the toolhead and the tube may be off the hub. Plain Resume from QIDI's screen or Fluidd prints from the external spool, the filament the toolhead holds.

### One-print external choice writes `slot16` for every file tool
Choosing the external spool in either print dialog writes `value_t<n> = 'slot16'` for every tool in the file and leaves `enable_box` alone. Prep's existing external-tool branch then turns the Box off for the print and back on at its end, and `_VO_RESET_TOOL_MAPPINGS` restores identity mappings. The dialogs drop their Use QIDI Box switch. With Use QIDI Box off they write no mapping and show every filament on the external spool.
- *Alternative:* keep the dialogs' switch. Rejected because it changes the printer-wide setting from a one-print dialog, which is how operators lost track of it in #553.

### The printer-wide switch moves to the Box card
VO UI's Box card header (`BoxDeck.tsx`) and the VO screen's Box tab each get a Use QIDI Box switch that saves `enable_box` through the existing `boxCommands.setting` / `commands::use_box`. It is disabled while printing or paused, matching the tool map lock. `enable_box` leaves `BoxSettingsDialog`'s list.

## Risks / Trade-offs

- [The hub sensor reads filament left in the hub after a failed load, as in #553's later prints] → Detection doesn't fire, and print start behaves as today. The spec limits detection to a clear hub on purpose.
- [`PAUSE` during print start leaves heaters as `PAUSE` sets them] → Prep pauses right after homing, before the purge heats. `RESUME`'s rerun of prep heats as a normal start does.
- [QIDI Studio prints can't say how many filaments they use] → They ask whenever detection fires. That's one extra tap, never a wrong guess.
- [Cancel's vendor path may run Box steps while `enable_box` is 1] → Cancel during a pending choice must not move a Box slot. A harness test covers it, and the cancel path skips Box unload while the flag is set if it doesn't already.

## Migration Plan

No saved state changes. `_VO_START_SPOOL_CHOICE` is a new macro with no saved variables. Files sliced with older packs lack `TOOLCHANGES` and ask when detection fires, where today they load a Box slot. Rollback is the previous package.

