## Context

Every pause ends in `PAUSE`, which `vo_pause_timeout` already wraps. Pauses that need the operator come from:

- the toolhead sensor's runout (`VO_FILAMENT_SENSOR_RUNOUT`), which sets QIDI's sub status `ext_filament_exhausted`, `box_filament_exhausted`, or, after `AUTO_RELOAD_FILAMENT` fails, `auto_reloading_failed`;
- QIDI's Box code, which pauses the print and leaves `multi_color_controller.task.is_paused` with the step it stopped on, and `vo_box_flow_recovery`, which pauses after a tool change fails and prints why;
- `vo_step_loss_monitor`, whose status holds its `message`;
- the print start's spool question (`_VO_START_SPOOL_CHOICE`, `PAUSE E=0`);
- the print file and macros: a slicer's pause, `M600` (QIDI's `PAUSE ... P=2`), `M0`.

Operators pause through Moonraker's `printer.print.pause`, which calls Klipper's `pause_resume/pause` webhook, or by typing `PAUSE` in a console, which arrives through `gcode/script`.

Valve Oil UI's Home and the VO screen already show a Box slot runout (`vo_box_runout_continue`) and the spool question with screens of their own. `vo_load_alert` already plays a tune on the beeper and breathes the RGB light while an external spool load waits.

## Goals / Non-Goals

**Goals:** a sound and an explanation for every pause the operator didn't ask for, reusing the load alert's tune, light, and schedule.

Runouts: `vo_box_runout_continue` handles only a Box slot runout. `VO_RUNOUT_CONTINUE SLOT=<n>` saves slot n as the running tool's `value_t<tool>` and resumes, so QIDI's resume loads it, and Valve Oil UI and the VO screen list every loaded Box slot, suggesting one with the same filament. Both runouts are caught at the toolhead sensor, so the tail is already past it and nothing is left in the tube. With a Y-merged tube, the hub's and the external spool's paths meet before the toolhead.

**Non-Goals:** phone or browser notifications; a new tune setting; changing what an operator's own pause does; a Load button on the pause card; changing temperatures, fans, or flow for another material.

## Decisions

- **Quiet for the operator's own pause.** `vo_load_alert` wraps Klipper's `pause_resume/pause` endpoint and `gcode/script`. A `PAUSE` that runs inside the endpoint, or inside a `gcode/script` whose whole script is `PAUSE`, `M601`, or `M25`, is the operator's. Any other pause alerts. A macro the operator runs that then pauses (say a Box load that fails) alerts, since the pause is still news.
- **One alert, two kinds of wait.** The pause alert is a second kind of wait in `vo_load_alert`, sharing its tune player, light, and schedule. A load wait during a pause (the operator loading the external spool after a runout) takes over from the pause wait, so the two never play at once. The pause wait ends quietly when the print resumes or is cancelled, or when Klipper's state leaves ready.
- **The reason, read once the pause settles.** The pause settles once Klipper's G-code lock has been free for 1 s, so a pause that QIDI's automatic reload or Box recovery resumes from by itself, inside the command that paused, gets no call. The call plays then, and the module reads, in order: the spool question pending → `spool_choice`; sub status `ext_filament_exhausted` → `external_runout`; `box_filament_exhausted` → `box_runout`; `auto_reloading_failed` → `reload_failed`; the Box task paused → `box_step`, with its step; the step-loss monitor pausing (its pause or recover action running when `PAUSE` ran) → `step_loss`; otherwise `paused_by_print`. The status reports `{reason, step, since}` while paused on its own, and `null` otherwise. The reason is kept until the print resumes or is cancelled, since sub statuses change while the operator fixes things.
- **Text lives in the UIs.** The module reports a reason code. Valve Oil UI words it with its translations and the VO screen in English, as each does for its other status. `box_step` shows the Box card's last error text where Valve Oil UI has it.
- **Runouts continue from any source.** `VO_RUNOUT_CONTINUE` also takes an external spool runout (sub status `ext_filament_exhausted`), and takes `SLOT=16`, the external spool. A Box slot from an external runout turns **Use QIDI Box** on for the rest of the print and resumes, so QIDI's resume loads the slot. The external spool from a Box runout records the external spool as loaded (QIDI's own record fails during a print on several builds), turns **Use QIDI Box** off for the rest of the print, as the print-start external choice does, and starts QIDI's external load, where the operator pushes filament in and the load alert answers; the print resumes once it's loaded. Either way the setting is put back when the print ends, as the print-start choice puts it back: `vo_box_off_for_external_tool` turns it back on, and a new `vo_box_on_for_runout` turns it back off, at the print's end or, after a cancel, at the next print start. An external load that's stopped puts it back at once.
- **Which slots are offered.** A slot's family comes from the `type` its filament has in QIDI's filament list or Valve Oil's filament catalog (slot 16's for the external spool): upper-cased, without a trailing `+`, without a filler suffix (`-CF` or `-GF`, with or without a number, as in `UltraPA-CF25`), without `-AERO` and what follows it, and without a support `-S`. Then PET counts as PETG, and every nylon (PA, PA6, PA12, UltraPA, PAHT) as PA. So PLA, PLA-CF, PLA+, and PLA-S are one family, and PETG-GF, PET-CF, and PETG another. A slot is offered when its family matches the family that ran out, in any color, and the one QIDI's reload would pick (same filament, color, and vendor) comes first. When the filament that ran out has no type (no filament set, or a blank type), every loaded slot is offered with its filament shown. A slot with no type is offered only then. The external spool is offered after a Box runout whatever its filament, since it's what the operator puts in.
- **One list, from the printer.** `vo_box_runout_continue` works out the choices and reports them in its status (`source`, `runout_slot`, `family`, `choices` in order, `suggested`), with which one QIDI's reload would pick. Its `runout` is true for an external spool runout only with a Box connected. Valve Oil UI and the VO screen show that list, and `VO_RUNOUT_CONTINUE` refuses a slot that isn't on it, so the family table lives in one place.
- **No temperature changes.** The rest of the print keeps the file's temperatures, fans, and flow, and `RESUME` heats to the temperature the print paused at. Matching the family is what keeps that reasonable, and fillers don't change the temperatures enough to matter.
- **Cards.** Valve Oil UI's Home shows the card on the print card, above the progress, where the runout and spool question screens go. The VO screen shows it on Printing, under the progress, in the warning color its top bar uses for a runout. `box_runout` and `spool_choice` keep their own screens, so neither shows the card. `external_runout` with a Box connected shows the runout screen instead, with its choices; without a Box it shows the card.

## Risks / Trade-offs

- A slicer pause the operator planned (a colour change at a layer) also sounds. That's wanted, since they're often away, and the tune can be turned off.
- Fluidd and QIDI's touchscreen app get the sound and light but not the card.
- Use QIDI Box turned on for an external runout loads through the hub. With the hub's tube taken off rather than Y-merged, a Box slot feeds out of the hub, as in #597. The runout screen says the slot loads through the hub before it's chosen.
- The 1 s settle can show the generic reason for a pause whose cause sets its status later than that. The card then names the print file or a macro.
