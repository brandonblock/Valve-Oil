# Proposal

## Why

Stepper motors run a little ahead of and behind each commanded microstep, the same way in every electrical cycle (4 full steps, 0.78 mm of belt on these printers). The toolhead picks that ripple up as vibration at the motor's harmonics, which is one cause of fine vertical banding on walls. tetsu97/klipper-phase-correction (GPL-3.0) cancels it by shifting when each STEP pulse lands. On the test Plus 5 (TMC2240 X/Y, Valve Oil's Klipper, upstream f1fda56 sideloaded on 2026-12-08), its randomised on/off check measured 89 % less motor vibration on X and 84 % less on Y, and 58 % and 44 % less of all toolhead vibration above 20 Hz.

Upstream can't simply be installed here, for four reasons:
- It needs Klipper v0.14's step generation, which only Valve Oil's Klipper has.
- It compiles a C helper with gcc on the printer.
- It analyzes in numpy inside Klipper's process. On the Plus 5 that blocked Klipper's main loop for 0.4–0.6 s at every measurement and 1.3 s for each report. Blocks like that slip the Max 4's closed-loop motors (#454).
- It refused the Plus 5's X motor until its tolerance was widened. The Plus 5's TMC2240s rest half a microstep off the grid, and Klipper's phase tracking flips by one microstep at every home.

## What Changes

- Valve Oil's Klipper gets a per-stepper step-timing correction in its step generator. It is built into the prebuilt `c_helper.so`, and step output is unchanged while the correction is off.
- A new Klipper module, `vo_phase_correction`, does these things:
  - It measures each X/Y motor's ripple with the toolhead accelerometer.
  - It stores a per-motor correction profile and applies it on every start.
  - It checks the driver setup and the motor's electrical angle before applying the profile, and never corrects homing or probing moves.
  - It provides `VO_PHASE_CORRECTION_CALIBRATE`, `_VERIFY`, `_ENABLE`, `_DISABLE`, `_STATUS`, `_RESTORE` and `_STOP`.
- The per-measurement and result analysis is a Rust port in `vo-services`, run as a separate low-priority process. Klipper loads no numpy.
- It runs on printers whose X and Y motors have Trinamic drivers with a readable microstep counter, under Valve Oil's Klipper. Today that is the Plus 5, and the Q2 once Valve Oil supports it. On QIDI's Klipper and on printers without such drivers (Max 4, Smart 5), the commands refuse and the status says why.
- Valve Oil UI's Tune → Motion gets a Phase correction card. It shows each motor's state, switches the correction on and off, starts calibration and verification, and draws verification results.
- The angle is taken from the driver's microstep counter itself, so a driver resting between microsteps is corrected rather than refused.
- Valve Oil's Klipper fixes QIDI's CoreXY homing, which homed only the last axis of `G28 X Y`. The calibration tests home both axes with one `G28`.

## Capabilities

### New Capabilities

- `phase-correction`: measuring and correcting X/Y motor ripple through step timing, its profile, its safety checks, and its Calibrate card.

### Modified Capabilities

None.

## Impact

- `klipper/klippy/chelper/` (step-generation correction hook and per-stepper step compression tolerance), `klipper/klippy/stepper.py`, and the committed `c_helper.so` build.
- `klipper/klippy/kinematics/corexy.py` (each axis of a multi-axis `G28` homes) and `klipper/README.md`.
- `installer/klipper/extras/phase_correction.py` (new, installed as `vo_phase_correction.py`), `installer/klipper/macros/phase_correction.cfg`, per-printer calibration area in `installer/klipper/printers/`, and `installer/package.yaml`.
- `rust/vo-services/src/phase_correction/` (new `phase-correction` subcommand) and the committed printer program.
- `ui/src/components/tune/` Phase correction card and charts, with translations.
- `docs/`, `CHANGELOG.md`, `THIRD_PARTY_NOTICES.md` (klipper-phase-correction's copyright, and the Prusa Buddy firmware it credits).
- `openspec/observations/qidi-platform.md`: the Plus 5's half-microstep MSCNT and Klipper's phase flips.
- Results live in `config/vo_phase_correction/`, which Moonraker serves.
