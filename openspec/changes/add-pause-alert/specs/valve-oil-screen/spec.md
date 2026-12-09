## ADDED Requirements

### Requirement: The touchscreen says why the print paused
While `vo_load_alert` reports a pause reason other than `box_runout` or `spool_choice`, the VO screen's Printing screen SHALL show a card under the progress, in the warning color, saying why the print paused and what to do, as Valve Oil UI's card does.

#### Scenario: External spool runout on the touchscreen
- **WHEN** the reason is `external_runout`
- **THEN** the card says the external spool ran out at the toolhead and to load filament before resuming

#### Scenario: The operator's own pause on the touchscreen
- **WHEN** no reason is reported
- **THEN** Printing shows as it does for any pause

### Requirement: Runout choices on the touchscreen
The VO screen's runout screen SHALL list the sources a runout can continue from, as `VO_RUNOUT_CONTINUE` accepts them: the matching Box slots, the one QIDI's reload would pick first, and the external spool after a Box slot runout. It SHALL show for an external spool runout when a Box is connected, and say before a Box slot is chosen that it loads through the hub.

#### Scenario: External runout with a Box on the touchscreen
- **WHEN** the external spool runs out with a Box connected
- **THEN** the runout screen lists the matching Box slots instead of the pause card
