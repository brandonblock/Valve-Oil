## Why

QIDI's external spool load heats the nozzle and then waits, retrying its bite or load step, until someone pushes filament into the toolhead. Nothing on the printer says when that wait starts, so the operator stands by the printer watching the nozzle temperature or comes back to find the nozzle has been hot for minutes. An operator asked for a beep.

## What Changes

- A Klipper module, `vo_load_alert`, plays a tune's call on the beeper when QIDI's external load starts waiting for filament at the toolhead, again 20 s later, then every 45 s for 5 minutes. When the toolhead sensor sees filament, it plays the tune's answer. The beeper has one pitch, so tunes are rhythms: knock, heartbeat, morse, clave, sonar, and bounce.
- On printers with QIDI's RGB light, the light breathes amber for the whole wait, shows green for 2 s when the filament goes in, and then goes back to what `VO_LIGHT_EFFECT` last set.
- Saved settings `vo_load_alert_tune` (a tune or `off`, default `knock`) and `vo_load_alert_light` (default `1`), shown in Valve Oil UI's Settings → Printer under a new Alerts group, with a Play button for the chosen tune.
- `VO_LOAD_ALERT_TEST [TUNE=] [PART=call|answer|both]` plays a tune.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: the external spool load alert, its settings, and its test command.

## Impact

- `installer/klipper/extras/load_alert.py`, `installer/klipper/macros/load_alert.cfg`, `installer/package.yaml`.
- `ui/src/state/vo-settings.ts`, `ui/src/components/settings/PrinterSettings.tsx`, translations.
- `docs/qidi-box.md`, `docs/settings.md`.
