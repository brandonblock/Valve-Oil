## Why

A USB QIDI Box heater runs on its AHT20 air sensor, but its heating plate carries two NTC sensors (`heater_temp_a_boxN`, `heater_temp_b_boxN`) whose 130 °C `max_temp` makes Klipper shut the printer down, stopping any print. At full power the plate runs far above the air:

- 2026-12-19, Plus 5, one Box heating from 15 °C to 45 °C: the plate peaked at 92.7 °C with the air at 44.3 °C, about 48 °C above it (`measurements/box_heat_45c_20261219.csv`, outside this repository).
- Issue #159, Max 4: heating to 65 °C, the plate read 102.1 °C with the air at 58.1 °C and still at full power (`openspec/observations/qidi-box/link-failures.md`).
- 2026-10-22, Max 4: one Box's two plate sensors read 75.9 °C and 90.3 °C at the same moment, so one plate can run 14 °C hotter on one side.

Heating to the 65 °C Valve Oil allows leaves the plate within 15 to 20 °C of the shutdown, and a Box with a stalled fan or a covered vent goes past it. Nothing in Valve Oil or QIDI's code watches the plate before Klipper's shutdown.

## What Changes

- From 110 °C on the hotter plate sensor, the Box heater's output is held back, falling to nothing at 120 °C, and rises again as the plate cools. Below 110 °C nothing changes.
- A printer warning names the Box while it is held back and for a minute after.
- A heat held back until QIDI's heater check gives up ends with QIDI's `QDE_005_001`, which turns off only that Box's heat.

Not part of this change: AHT20 read error reporting, and changing the 65 °C target limit or the heater's PID.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-box-heat-and-spools`: a new requirement, QIDI Box heating plate limit.

## Impact

- `installer/klipper/extras/box_heater_refresh.py`, `installer/klipper/extras/printer_warnings.py`, and their tests.
- `docs/qidi-box.md` and `CHANGELOG.md`.
