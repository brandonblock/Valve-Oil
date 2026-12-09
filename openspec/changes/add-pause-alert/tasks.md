## 1. Klipper module

- [x] 1.1 `vo_load_alert`: wrap `pause_resume/pause` and `gcode/script` to mark the operator's own pause; on any other `PAUSE`, start a pause wait with the load alert's schedule, tune, and light, ended quietly by resume, cancel, or Klipper leaving ready, and handed to a load wait that starts during it.
- [x] 1.2 Read the reason when the pause settles (Klipper's G-code lock free for 1 s), report `pause: {reason, step, since}` or `null`, and keep it until resume or cancel.
- [x] 1.3 Tests: each reason, the operator's pause from the endpoint and the console, a macro the operator runs that pauses, resume and cancel during the reminders, a load wait during a pause, the tune off with the light on.
- [x] 1.4 A `gcode_flow/` scenario: an external spool runout mid-print pauses with `external_runout` and alerts; Pause from Moonraker doesn't.

- [x] 1.5 `vo_box_runout_continue`: take an external spool runout and `SLOT=16`; offer by material family (fillers, AERO, and support stripped, PET as PETG, nylons as PA; unknown → every loaded slot) and report the choices in status; refuse a slot that isn't offered; switch Use QIDI Box for the rest of the print and put it back at print end; for the external spool, start QIDI's external load and resume once loaded.
- [x] 1.6 Tests and `gcode_flow/` scenarios: Box → Box another color, PLA-CF → PLA, each family rule over every type in QIDI's lists, another material refused, external → Box, Box → external, unknown material, the setting put back at print end.

## 2. Valve Oil UI

- [x] 2.1 `PauseReason` card on Home with the text for each reason, Resume, and the Box's last error for `box_step`; en, es, ru.
- [x] 2.2 The runout screen: the printer's choices, the external spool after a Box runout, shown for an external runout with a Box, the hub note.
- [x] 2.3 The Alerts group's tune line says it also plays when a print pauses on its own.

## 3. VO screen

- [x] 3.1 The card on Printing, its texts matched to Valve Oil UI's, a fixture for `external_runout` without a Box and one for `box_step`.
- [x] 3.2 The runout screen's choices from the printer's list, with fixtures for an external runout with a Box and a Box runout offering the external spool.

## 4. Docs

- [x] 4.1 `docs/print-start.md` (a print that pauses on its own), `docs/qidi-box.md` Load alert, `docs/settings.md`, `CHANGELOG.md`.

## 5. Hardware

- [ ] 5.1 On a printer, pull the external spool's filament mid-print: the pause, the tune, the light, and the card in Valve Oil UI and on the VO screen; then Pause from Valve Oil UI and check it stays quiet.
- [ ] 5.2 On a printer with a Box and a Y-merged tube: an external runout continued from a Box slot, and a Box runout continued from the external spool, each finishing the print.
