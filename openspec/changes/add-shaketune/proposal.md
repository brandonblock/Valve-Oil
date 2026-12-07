# Proposal

## Why

Operators install Shake&Tune (Frix-x/klippain-shaketune, GPL-3.0) by hand for its belt comparison, input shaper graphs, vibration profiles and accelerometer orientation check. A hand install links into QIDI's Klipper, so it doesn't reach Valve Oil's Klipper (issue #380), and its link in `config/` stops Valve Oil's installer. Upstream also has performance problems on these hosts:
- matplotlib and numpy load into Klipper's own process (issue 291: about 63 MB and 2 s more).
- Every accelerometer sample is kept as a Python object until a test ends, and the garbage collector's pauses then stop Klipper's host ("Timer too close" on belt B, issues 238 and 285).
- Analysis forks Klipper's process.

Many community fixes have sat unmerged upstream for months.

## What Changes

- Shake&Tune's five tools become part of Valve Oil on both Klippers, under their upstream command names: `AXES_SHAPER_CALIBRATION`, `COMPARE_BELTS_RESPONSES`, `CREATE_VIBRATIONS_PROFILE`, `AXES_MAP_CALIBRATION` and `EXCITATE_AXIS_AT_FREQ`. They take upstream's parameters, plus develop's `MIN_SPEED`, `X_POS` and `Y_POS`.
- A Valve Oil Klipper module runs the moves and streams accelerometer samples to a file as they arrive, holding no sample in Python. It runs the moves through the running Klipper's own resonance test code, and restores acceleration and input shaping even when a test fails.
- The analysis is a Rust port in `vo-services` that runs as a separate low-priority process. Klipper loads no numpy or matplotlib. It writes each result as JSON beside the operator's other Valve Oil results, and Klipper's console shows the recommendation.
- The port includes the fixes upstream hasn't merged:
  - streaming samples (PRs 290 and 238/285)
  - no zero acceleration (271)
  - vectorized vibration interpolation with edge handling (279)
  - each belt's own peaks in the offset table (283)
  - no NaN similarity on a flat signal (268)
  - an inclusive last MHI range
  - damping estimated from the half-power points of the power spectrum (147)

  The last one is the one result that differs from upstream. Upstream's damping ratios read about 36% low.
- Valve Oil UI's Tune → Calibrate gets a Shake&Tune card. It starts each tool, lists past results, and draws them as charts. Recommended input shaper values can be saved from it.
- An existing hand install is taken over. The installer removes Shake&Tune's link in QIDI's Klipper and its Moonraker update entry. It leaves the operator's `[shaketune]` section, `shaketune.cfg` and earlier results in place. Valve Oil's module reads the `[shaketune]` options it shares with upstream.

## Capabilities

### New Capabilities

- `shaketune`: Shake&Tune's measurements and analysis run by Valve Oil, their results, and the Calibrate card.

### Modified Capabilities

- `installer-lifecycle`: an install takes over a hand-installed Shake&Tune.

## Impact

- `installer/klipper/extras/shaketune.py` (new, installed as `vo_shaketune.py`) and a compatibility module for the operator's `[shaketune]` section; `installer/klipper/macros/shaketune.cfg`; `installer/package.yaml`.
- `rust/vo-services/src/shaketune/` (new `shaketune` subcommand) and the committed printer program.
- `installer/runtime/` takeover of a hand install, and its tests.
- `ui/src/components/tune/` Shake&Tune card and charts, with translations.
- `docs/`, `CHANGELOG.md`, `THIRD_PARTY_NOTICES.md` (Shake&Tune's copyright).
- Results live in `config/vo_shaketune/`, which Moonraker serves.
