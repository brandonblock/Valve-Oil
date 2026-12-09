## 1. Klipper module

- [x] 1.1 `vo_motors_off`: a timer from `idle_timeout:ready`, cancelled at `idle_timeout:printing`, that runs `M84` unless a print is running or paused.
- [x] 1.2 Wait while a command, a manual Z calibration, a Box flow or tool change, a spool roll, or a Box slot move is in progress; skip when every motor is off.
- [x] 1.3 `vo_motors_off_minutes`: 0, 5, 10, 30, or 60, anything else 5, read at each Ready.
- [x] 1.4 Tests: the 5 minutes, the saved minutes, Never, values not offered, restart on activity, prints running or paused, each wait, motors already off, a failed `M84`.

## 2. Valve Oil UI and the VO screen

- [x] 2.1 Valve Oil UI: the setting in Settings → Printer's Motors group (was Motion safety), a numeric choice saved unquoted, translations.
- [x] 2.2 VO screen: Settings → Printer tab with Motors off when idle, the lucide Printer icon, the command matched to Valve Oil UI's, a fixture.

## 3. Docs

- [x] 3.1 `docs/print-start.md` Motors off between prints, `docs/settings.md`, `docs/valve-oil-ui.md`, `CHANGELOG.md`.

## 4. Hardware

- [x] 4.1 On a printer, home, wait 5 minutes, and check the motors and the mainboard fan turn off with heaters and fans unchanged. Smart 5, 2026-12-09: `G28` ended at 35.7 s, the motors went off 298.7 s later with the console line, the board fan stopped after its 30 s run-on, the part fan stayed at 20%, and heater targets stayed 0.
