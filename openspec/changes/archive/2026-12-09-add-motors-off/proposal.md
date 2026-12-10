## Why

QIDI turns the motors off at the end of a print and when Klipper's idle timeout runs out, which QIDI sets to 12 hours. After a home, a manual move, or a calibration the motors stay on for those 12 hours. Every printer's mainboard fan is a `controller_fan` that runs while the Z motors are on, at 60% on the Max 4, so it runs for 12 hours too. An operator found it still running the morning after a night of input shaper tests.

## What Changes

- A Klipper module, `vo_motors_off`, runs `M84` 5 minutes after Klipper's idle timeout reports Ready, unless a print is running or paused. It waits while a G-code command runs, a manual Z calibration is open, QIDI's Box code runs a flow or a tool change, or a Box slot motor is still turning.
- A saved setting, `vo_motors_off_minutes`: Never, 5 (the default), 10, 30, or 60 minutes, in Valve Oil UI's Settings → Printer and on a new Printer tab in the VO screen's Settings. Valve Oil UI's Motion safety group becomes Motors and holds it on every printer.
- Heaters, fans, and QIDI's idle timeout are left as they are. The bed isn't moved before the motors turn off.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: motors off between prints.

## Impact

- `installer/klipper/extras/motors_off.py`, `installer/klipper/macros/motors_off.cfg`, `installer/package.yaml`.
- `ui/src/state/vo-settings.ts` (a choice setting can save a number), translations.
- `rust/crates/vo-screen/src/screens/settings/printer.rs`, the Printer icon, `commands::motors_off_minutes`.
- `docs/print-start.md`, `docs/settings.md`, `docs/valve-oil-ui.md`.
