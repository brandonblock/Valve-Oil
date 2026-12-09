## ADDED Requirements

### Requirement: Home says why the print paused
While `vo_load_alert` reports a pause reason other than `box_runout` or `spool_choice`, Valve Oil UI's Home SHALL show, on the print card above the progress, why the print paused and what to do, with Resume.

#### Scenario: External spool runout
- **WHEN** the reason is `external_runout`
- **THEN** the card says the external spool ran out at the toolhead and to load filament before resuming

#### Scenario: A Box step failed
- **WHEN** the reason is `box_step`
- **THEN** the card names the Box step and shows the Box's last error when there is one

#### Scenario: The operator's own pause
- **WHEN** no reason is reported
- **THEN** no card shows

### Requirement: Runout choices on Home
Valve Oil UI's Home SHALL list the sources a runout can continue from, as `VO_RUNOUT_CONTINUE` accepts them: the matching Box slots, the one QIDI's reload would pick first, and the external spool after a Box slot runout. It SHALL show for an external spool runout when a Box is connected, and say before a Box slot is chosen that it loads through the hub.

#### Scenario: External runout with a Box
- **WHEN** the external spool runs out with a Box connected
- **THEN** the runout screen lists the matching Box slots instead of the pause card
