## MODIFIED Requirements

### Requirement: Pause reason
While a print is paused without the operator asking, `vo_load_alert` SHALL report the reason, read once the pause settles and kept until the print resumes or is cancelled: `spool_choice`, `tangled`, `external_runout`, `box_runout`, `reload_failed`, `box_step` with the Box step, `step_loss`, `z_offset`, or `paused_by_print`.

#### Scenario: A Box step fails
- **WHEN** QIDI's Box code pauses the print with its task paused on `EXT_CUT`
- **THEN** the reason is `box_step` and the step is `EXT_CUT`

#### Scenario: The Box load at print start fails
- **WHEN** print start pauses because its Box load failed
- **THEN** the reason is `box_step` and the step is `BOX_LOAD`

#### Scenario: The Z offset can't be measured
- **WHEN** print start pauses because its Z offset measurement failed, also after a retried Box load
- **THEN** the reason is `z_offset`

#### Scenario: A slicer pause
- **WHEN** the print file's `M600` pauses the print
- **THEN** the reason is `paused_by_print`
