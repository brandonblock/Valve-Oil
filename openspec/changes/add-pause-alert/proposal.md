## Why

An operator's external spool filament broke mid-print, the print paused, and nothing told them: no sound, and the VO screen's top bar only said `Paused · 42%`. Valve Oil UI shows the same. Only a Box slot runout and the start-of-print spool question get a screen that says why the print paused, and no pause makes a sound. QIDI's touchscreen app showed a popup for a runout, which the VO screen replaced.

## What Changes

- When a print pauses on its own, the beeper plays the load alert's tune and the RGB light breathes amber, on the load alert's schedule: once the pause settles, 20 s later, then every 45 s for 5 minutes. A pause that QIDI's automatic reload resumes from by itself doesn't sound. It stops when the print resumes or is cancelled. The tune and light are the load alert's settings (`vo_load_alert_tune`, `vo_load_alert_light`), so **Off** silences both alerts.
- A pause the operator asked for stays quiet: Pause in Valve Oil UI, the VO screen, Fluidd, or QIDI's app (Klipper's `pause_resume/pause` endpoint), and `PAUSE`, `M601`, or `M25` typed alone in a console.
- `vo_load_alert` reports why the print paused: the external spool ran out, a Box slot ran out, a Box reload failed, a Box step failed, the step-loss monitor stopped it, the print start's spool question, or the print file or a macro paused it (a slicer pause, `M600`, `M0`).
- Valve Oil UI's Home and the VO screen's Printing screen show a card while the print is paused on its own, saying why and what to do, with Resume. The existing Box runout and spool question screens keep their place and gain only the sound.
- The Alerts group in Settings → Printer says the tune plays for pauses too.
- A runout can continue from another source, whichever ran out. After a Box slot runout, the runout screen offers the Box slots of the same material family and the external spool. After an external spool runout with a Box connected, it offers the Box slots of the external spool's family. The family is the filament's `type` without fillers and variants: PLA, PLA-CF, PLA+, and PLA-S are all PLA, PET and PETG are one family, and so are all nylons. When the filament that ran out has no known type, every loaded slot is offered with its material shown. The printer works out the list, and Valve Oil UI and the VO screen show it. The nozzle goes back to the print's temperature on resume, as today. Valve Oil doesn't change temperatures for another material.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: the pause alert and its reasons.
- `valve-oil-home-controls`: the paused-print card in Valve Oil UI.
- `valve-oil-screen`: the paused-print card on the VO screen.

## Impact

- `installer/klipper/extras/load_alert.py`, `installer/klipper/extras/box_runout_continue.py`, and their tests.
- `ui/src/screens/Home.tsx`, a new `ui/src/components/printing/PauseReason.tsx`, `ui/src/state/`, translations.
- `rust/crates/vo-screen/src/screens/print_flow/`, `src/data/`, a fixture.
- `docs/print-start.md`, `docs/qidi-box.md` (Load alert), `docs/settings.md`, `CHANGELOG.md`.
