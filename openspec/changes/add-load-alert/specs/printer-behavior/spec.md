## ADDED Requirements

### Requirement: External spool load alert
While QIDI's external spool load is in its bite or load step and the toolhead filament sensor has read no filament for at least 1 s, Valve Oil configuration SHALL play the call of the tune in `vo_load_alert_tune` on the beeper, again 20 s later, then every 45 s until 5 minutes after the wait started. When the sensor sees filament, it SHALL play the tune's answer. A wait that ends without filament SHALL end without the answer.

#### Scenario: Filament back out
- **WHEN** filament goes in, gets the answer, and comes back out while the load still waits
- **THEN** the next call plays 20 s after the answer

#### Scenario: Filament pushed in after a call
- **WHEN** an external spool load reaches its load step with the toolhead empty and the default tune
- **THEN** the beeper knocks shave-and-a-haircut, and when the sensor sees filament it knocks two bits

#### Scenario: Load stopped
- **WHEN** the operator stops the load while it waits
- **THEN** no answer plays and no further call plays

### Requirement: External spool load alert tunes
`vo_load_alert_tune` SHALL be `knock` (the default), `heartbeat`, `morse`, `clave`, `sonar`, `bounce`, or `off`, which plays nothing. Each note and gap SHALL be at least 100 ms, and the beeper SHALL end off. The alert SHALL NOT move a motor, heat, or change QIDI's flow.

#### Scenario: Tune off
- **WHEN** `vo_load_alert_tune` is `off` and an external spool load waits for filament
- **THEN** the beeper stays silent, and the light still breathes amber unless `vo_load_alert_light` is `0`

### Requirement: External spool load alert light
On printers with QIDI's RGB light, while the alert's wait lasts, the light SHALL breathe amber, unless `vo_load_alert_light` is `0`. When the sensor sees filament, the light SHALL show green for 2 s and then return to the effect `VO_LIGHT_EFFECT` last set. A wait that ends without filament SHALL return the light at once. The alert SHALL NOT change `VO_LIGHT_EFFECT`'s saved effect.

#### Scenario: Light returns to the operator's effect
- **WHEN** the light was off and filament goes in during the wait
- **THEN** the light breathes amber during the wait, shows green for 2 s, and turns off

### Requirement: External spool load alert settings and test
Valve Oil UI SHALL show `vo_load_alert_tune` and, on printers with the RGB light, `vo_load_alert_light` in Settings → Printer, with a Play button that runs `VO_LOAD_ALERT_TEST` for the chosen tune. `VO_LOAD_ALERT_TEST [TUNE=] [PART=call|answer|both]` SHALL play a tune's call, answer, or both on the beeper, defaulting to the saved tune and both. It SHALL refuse an unknown tune or part, and a printer without `[output_pin beeper]`.

#### Scenario: Previewing a tune
- **WHEN** the operator chooses Sonar and presses Play
- **THEN** the beeper plays Sonar's call, then its answer
