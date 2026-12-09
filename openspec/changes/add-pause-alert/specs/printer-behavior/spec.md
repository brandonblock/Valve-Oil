## ADDED Requirements

### Requirement: Pause alert
When a print pauses without the operator asking, Valve Oil configuration SHALL play the call of the tune in `vo_load_alert_tune` on the beeper and breathe the RGB light amber when `vo_load_alert_light` is on, once the pause settles (no command running for 1 s), again 20 s later, then every 45 s until 5 minutes on. The alert SHALL end quietly when the print resumes or is cancelled.

#### Scenario: External spool runout
- **WHEN** the toolhead sensor runs out while printing from the external spool and the print pauses
- **THEN** the tune plays and the light breathes amber, and the reason is `external_runout`

#### Scenario: QIDI's automatic reload takes over
- **WHEN** a Box slot runs out, the print pauses, and QIDI's automatic reload loads another slot and resumes inside the runout's command
- **THEN** no tune plays and no reason is reported

#### Scenario: The operator pauses
- **WHEN** the operator presses Pause in Valve Oil UI, the VO screen, or Fluidd
- **THEN** no tune plays and no reason is reported

#### Scenario: Resumed before the reminders end
- **WHEN** the print resumes 30 s after an alerting pause
- **THEN** no further call plays and the light goes back to what `VO_LIGHT_EFFECT` last set

#### Scenario: Loading during the pause
- **WHEN** an external spool load waits for filament while the print is paused on a runout
- **THEN** the load alert's call and answer play, and the pause alert plays nothing meanwhile

#### Scenario: Tune off
- **WHEN** `vo_load_alert_tune` is `off`
- **THEN** a pause plays nothing, and the light still breathes when `vo_load_alert_light` is on

### Requirement: The operator's own pause is quiet
A pause from Klipper's `pause_resume/pause` endpoint, or from a console script that is only `PAUSE`, `M601`, or `M25`, SHALL NOT alert or report a reason.

#### Scenario: PAUSE typed in a console
- **WHEN** the operator types `PAUSE` in Fluidd's console during a print
- **THEN** no tune plays and no reason is reported

### Requirement: Pause reason
While a print is paused without the operator asking, `vo_load_alert` SHALL report the reason, read once the pause settles and kept until the print resumes or is cancelled: `spool_choice`, `external_runout`, `box_runout`, `reload_failed`, `box_step` with the Box step, `step_loss`, or `paused_by_print`.

#### Scenario: A Box step fails
- **WHEN** QIDI's Box code pauses the print with its task paused on `EXT_CUT`
- **THEN** the reason is `box_step` and the step is `EXT_CUT`

#### Scenario: A slicer pause
- **WHEN** the print file's `M600` pauses the print
- **THEN** the reason is `paused_by_print`

### Requirement: Continue after any runout
A print paused by a Box slot runout or an external spool runout SHALL be able to continue, through `VO_RUNOUT_CONTINUE SLOT=<n>`, from a loaded Box slot of the same material family as the filament that ran out, in any color, or, after a Box slot runout, from the external spool (`SLOT=16`). When the filament that ran out has no type, every loaded slot SHALL be offered. `vo_box_runout_continue` SHALL report the choices, and any other slot SHALL be refused.

#### Scenario: Box runout to a slot of another color
- **WHEN** slot 1A with red PLA Matte runs out and 2B holds blue PLA Silk
- **THEN** 2B is offered, and continuing from it loads 2B and resumes at the print's temperature

### Requirement: Material families for runouts
A filament's family SHALL be its `type` in QIDI's filament list or Valve Oil's filament catalog, without a trailing `+`, a filler suffix (`-CF`, `-GF`, with or without a number), an `-AERO` variant, or a support `-S`, with PET counted as PETG and every nylon (PA, PA6, PA12, UltraPA, PAHT) as PA.

#### Scenario: A filled filament to its plain one
- **WHEN** slot 1A with PLA-CF runs out and 1B holds PLA Basic
- **THEN** 1B is offered

#### Scenario: Another material isn't offered
- **WHEN** slot 1A with PLA runs out and 1B holds PETG
- **THEN** 1B isn't offered, and `VO_RUNOUT_CONTINUE SLOT=1` is refused

### Requirement: Continuing keeps the print's settings
Continuing after a runout SHALL keep the print's temperatures. A continue that changes between the Box and the external spool SHALL set Use QIDI Box for the rest of the print and put it back when the print ends.

#### Scenario: External runout to a Box slot
- **WHEN** the external spool set to PLA runs out during a print with a Box connected and 1C holds PLA
- **THEN** 1C is offered, and continuing from it turns Use QIDI Box on for the rest of the print, loads 1C, and resumes

#### Scenario: Box runout to the external spool
- **WHEN** a Box slot runs out and the operator chooses the external spool
- **THEN** Use QIDI Box is off for the rest of the print, the external load waits for filament, and the print resumes once it's loaded

#### Scenario: Unknown material
- **WHEN** the external spool has no filament set and runs out with a Box connected
- **THEN** every loaded Box slot is offered with its filament shown
