# Phase correction analysis

`vo-services phase-correction` plans and analyses Valve Oil's phase correction measurements for the Klipper module
`vo_phase_correction` (`installer/klipper/extras/phase_correction.py`). The Rust program decides every run, and Klipper
executes it. The design is in `openspec/changes/archive/2026-12-08-add-phase-correction/design.md`. In short:
- Klipper writes `setup.json` into a session folder and runs `start`. Each answer is one action, a run to make or the end.
- After each run Klipper writes the run's capture into the session folder and runs `next`, which analyses it and
  answers with the next action.
- Each invocation is a short process at nice 19 in the idle I/O class, on one thread, holding one capture's samples.
- Every file it writes goes through `.<name>.tmp`, `fsync` and a rename.

The analysis ports klipper-phase-correction (tetsu97/klipper-phase-correction, GPL-3.0, pinned at
f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7, plugin 0.14.0), which follows parts of Prusa's Buddy firmware. Constants keep
upstream's names and values.

| Module | Ports |
|---|---|
| `capture.rs` | the capture file (Shake&Tune's record format) |
| `lockin.rs` | `measure.py`: `detrend`, `harmonic_lockin`, `axes_lockin`, `axes_verdict`, the lock-in noise, `fit_line`, `displacement_um`, `sample_gap` |
| `plan.rs` | `measure.py` `Runner.plan` and `speeds_for`, `speeds.py` |
| `calibrate.rs` | `calibrate.py`: `point_steps`, `check_refine`, `point_retry`, `weak_retry`, `drive`, `calibrate_motor` |
| `models.rs` | `models.py`: the table model, `low_hold`, `point_weight`, `interval_checks` |
| `profiles.rs` | `profiles.py`: `validate_points`, `continuous`, `check_limits`, `speed_slope`, `build`, `tables_id`, `backup_previous` |
| `verify.rs` | `verify.py`: the randomised plan, `disp_spectrum`, `band_disp_um`, `binned`, `compare`, `pairs`, `total`, `disturbed`, `drop_keys`, `unreadable`, `worse_harmonics`, `sweep_curves`, `link_report` |
| `metrics.rs` | `metrics.py` |
| `num.rs` | Python's and numpy's rounding, `%g`, complex division and medians where the results depend on them |
| `setup.rs`, `session.rs`, `report.rs`, `mod.rs` | the setup, the session, its files and the command line |

## Command line

```
vo-services phase-correction start <session-dir>
vo-services phase-correction next <session-dir> <capture>
```

Both print exactly one action, a single line of JSON, on standard output.

| Exit | Meaning |
|---|---|
| 0 | An action is on standard output: `run`, `done` or `fail`. |
| 1 | An error outside the measurement, such as an unwritable folder or an unreadable `state.json`. The reason is the last line of standard error. The session is over. |
| 2 | A wrong command line. |

Klipper treats exit 1 as a `fail` with that reason. After `done` or `fail`, `next` answers `fail` again
("The session has ended.").

Every invocation reads `setup.json` again, so Klipper must leave it as it is during the session. Paths in `setup.json`
are printer paths. `next` reads `<capture>` and removes it once it has been analysed, so the session
folder holds at most one capture. Klipper removes the session folder when the session ends. It should live outside
`config/` (for example `/home/qidi/.cache/valve-oil/phase-correction/<session>/`), since Moonraker serves `config/`.

## `setup.json` (written by Klipper)

```json
{
  "format": "vo-phase-correction-setup", "version": 1,
  "mode": "calibrate",
  "session": "20261208-011209",
  "results_dir": "/home/qidi/printer_data/config/vo_phase_correction",
  "harmonics": [1, 2, 4],
  "motors": [
    {"name": "stepper_x", "period_mm": 0.78, "u": [0.5, 0.5, 0.0], "mcu": "mcu",
     "fingerprint": {"step_dist": 0.00609375, "phases": 128, "driver": "tmc2240", "wavetable": "default", "...": "..."}}
  ],
  "speeds": null,
  "max_speed": 250.0, "accel": 4000.0,
  "max_velocity": 500.0, "max_accel": 20000.0,
  "accel_chip": "lis2dw", "accel_rate": 1598.5,
  "center": [162.0, 162.0],
  "axis_minimum": [0.0, 0.0], "axis_maximum": [326.0, 325.0],
  "area": {"min": [10.0, 10.0], "max": [316.0, 310.0]},
  "margin": 10.0,
  "repeats": 3,
  "seed": null,
  "profile": null,
  "link": {"mcu": {"kind": "USB", "budget_kBs": 500.0}},
  "meta": {"software": "v0.14.0-valve-oil-26.12.06.1", "kinematics": "corexy"}
}
```

| Field | Meaning |
|---|---|
| `mode` | `calibrate` or `verify` |
| `session` | the stamp the reports are named by (`calibration-<session>.json`, `verify-<session>.json`) |
| `results_dir` | where `profile.json`, `profile.prev.json`, the reports and `progress.json` go |
| `harmonics` | the configured harmonics, ascending integers 1–8. Calibration calibrates all of them. |
| `motors` | in the order they are measured. `period_mm` is the electrical period in mm of motor travel (phases × step distance). `u` is the toolhead's displacement (x, y, z) per mm of this motor with the other motors still (upstream `motor_vector`), and its z must be 0. `mcu` names the motor's MCU for `link` (optional). `fingerprint` is upstream's driver fingerprint, stored with the motor's tables. |
| `speeds` | motor speeds in mm/s, or null for upstream's defaults (`CAL_FE` for calibration, `VER_FE` for verification, times `period_mm`, rounded to 0.1). At most 15, each finite and above 0. |
| `max_speed` | the highest toolhead speed (mm/s), `MAX_SPEED=` or `calibration_max_speed` |
| `accel` | the stroke acceleration in motor mm/s², `ACCEL=` or `calibration_accel` |
| `max_velocity`, `max_accel` | the toolhead's limits. A stroke's toolhead acceleration is capped at `max_accel`. |
| `accel_rate` | samples per second the accelerometer delivered before the session. Harmonics up to `0.375 × accel_rate` Hz are measured. |
| `center` | the calibration centre (x, y). Every stroke is centred on it. |
| `axis_minimum`, `axis_maximum`, `margin`, `area` | the box every stroke stays in (below). `area` may be null. |
| `repeats` | verification repeats, 2–10 (default 3) |
| `seed` | verification's random order, an integer, or null for a random seed (tests set it) |
| `profile` | the profile Klipper has loaded (the layout below), or null. Verification measures its tables as the `on` arm. Calibration keeps the entries of motors it doesn't replace. |
| `link` | per MCU, `kind` and `budget_kBs` for the link report (optional) |
| `meta` | anything, copied into the reports |

The box is `[max(axis_minimum + margin, area.min), min(axis_maximum − margin, area.max)]` on X and Y. A stroke runs
from `center − u·dir·length/2` to `center + u·dir·length/2`, so the travel between strokes stays inside the box too.
Klipper checks every move against the same box before queuing it and fails the session on a move outside it.

`start` answers `fail` when the setup isn't valid (with the field named), when a verified motor has no tables in
`profile`, or when no speed of a motor fits (upstream's message, naming the lowest speed's reason).

## Actions

### `run`

```json
{"action": "run", "run": 17, "motor": "stepper_x", "speed": 39.0, "dir": 1, "kind": "probe", "arm": null,
 "start": [148.21, 148.21], "end": [175.79, 175.79], "toolhead_speed": 27.577, "accel": 2828.427,
 "cruise": [0.00975, 0.99375], "settle": [0.1, 0.1, 0.05],
 "tables": {"stepper_x": {"pos": {"1": [[0.0, 0.01, 0.5]], "2": [], "4": []},
                          "neg": {"1": [[0.0, 0.01, 0.5]], "2": [], "4": []}}},
 "progress": {"done": 4, "total": 48}, "messages": []}
```

| Field | Meaning |
|---|---|
| `run` | the run's number in the session, from 1. The capture must carry it. |
| `motor`, `speed`, `dir` | the motor, its speed in mm/s, and its direction (1 or −1) |
| `kind` | `probe`, `check` or `refine` (calibration), or `verify` |
| `arm` | verification only: `off` or `on` |
| `start`, `end` | the stroke's toolhead X, Y. Klipper travels to `start` (the previous stroke's `end` when they match). |
| `toolhead_speed`, `accel` | the stroke's toolhead speed (mm/s) and acceleration (mm/s²). Klipper sets `max_accel` to `accel` and `minimum_cruise_ratio` to 0 for the stroke, with input shaping off. |
| `cruise` | the constant-speed part of the stroke, in seconds from the stroke move's start: `[v/a, v/a + cruise length/v]` |
| `settle` | seconds of dwell after the travel to `start`, of capture before the stroke, and of capture after it (upstream's `SETTLE_TRAVEL`, `SETTLE_PRE`, `SETTLE_POST`) |
| `tables` | the correction during this run. An object puts the filter on for each motor named, with exactly these tables in the profile's layout (an empty list is no correction for that harmonic, but the filter stays on with its 2 µs step compression), and every other motor off. Null puts the correction off for every motor. Calibration probes are constant tables, `[[0.0, mag, pha]]`, the same in both directions. The filter's speed parameters follow upstream's `speed_params` from these tables. |
| `progress` | `done` and `total` for the status. Calibration counts points (a speed in one direction, `2 × speeds` per motor) and verification counts runs. |
| `messages` | console lines since the last action. The first run's begin with the plan (skipped speeds, speeds, about how long). Later ones carry each speed's points and retries once both its directions are done, and warnings. |

### `done`

```json
{"action": "done", "profile": "/home/qidi/printer_data/config/vo_phase_correction/profile.json",
 "report": "/home/qidi/printer_data/config/vo_phase_correction/calibration-20261208-011209.json",
 "accepted": ["stepper_x", "stepper_y"], "kept": [], "summary": ["..."], "messages": [], "progress": {...}}
```

`profile` is null when nothing in the profile changed: always after a verification, and after a calibration in which
no motor got a usable table. `accepted` lists the motors whose tables were replaced, `kept` those that kept their
previous tables. Klipper loads the profile and switches the correction on when `profile` isn't null. `summary` is
the console's closing lines.

### `fail`

`{"action": "fail", "message": "...", "messages": [...]}`. Nothing is written to the profile and no report is written.
Klipper restores everything and reports `message`.

## Capture (written by Klipper, one per run)

Shake&Tune's record format (`../shaketune/README.md`), with `format` `vo-phase-correction-capture`, version 1:
- first record: `{"format": "vo-phase-correction-capture", "version": 1, "tool": "phase_correction", "created": ..., "params": {...}}`
- sample records: `{"m": "run", "n": <count>}` and `count` × (time, x, y, z) as little-endian f64. Time is print time
  in seconds and x, y, z are the accelerometer's mm/s² after its `axes_map`.
- last record: `{"end": true}`. A capture without it is refused.

| `params` | Meaning |
|---|---|
| `run`, `motor`, `speed`, `dir` | copied from the action. A capture that doesn't match the pending run fails the session. |
| `cruise` | `[t0, t1]`, the cruise's print times (the stroke move's start print time plus the action's `cruise`) |
| `angle0` | the electrical angle in rad at `t0`, in the frame the step filter uses (angle₀ + k·(position − origin)) |
| `angle_rate` | dθ/dt over the cruise in rad/s, signed: `dir_sign × dir × 2π × speed / period_mm`. Its size must be within 1e-6 of `2π × speed / period_mm`. |
| `tx_bytes` | bytes sent to the motor's MCU during the stroke (`bytes_write` difference), or null |
| `cs_actual`, `stealth` | optional, upstream's [lowest, median] CS_ACTUAL and [stealth reads, reads] in the cruise, copied into verification rows |

The capture should hold samples from `settle[1]` before the stroke to `settle[2]` after it. Only samples inside
`cruise` are analysed. The angle of each sample is `angle0 + angle_rate × (t − t0)`, the commanded trajectory.

## `state.json` (private)

The session's plan and every analysed run, rewritten by each invocation. Nothing else reads it. Floats that decide
the next run are stored as their bits so that every invocation replays the same decisions.

## `progress.json` (in `results_dir`)

Rewritten by `start` and every `next`, so the card can draw the session as it runs.

```json
{"format": "vo-phase-correction-progress", "version": 1, "session": "20261208-011209", "mode": "calibrate",
 "done": 4, "total": 48, "current": {"motor": "stepper_x", "speed": 39.0, "dir": 1, "kind": "probe", "arm": null},
 "points": [{"motor": "stepper_x", "speed": 19.5, "dir": 1, "harmonic": 1, "before_um": 0.305, "after_um": 0.277, "ok": false}],
 "runs": []}
```

`current` is the run being made (null at the end). Calibration fills `points`, one per finished harmonic of a point,
and verification fills `runs` with `{"motor", "speed", "dir", "arm", "repeat", "harmonic_um", "band_um"}`.

## Profile (`results_dir/profile.json`)

Upstream's version 2 layout, written only by `done` with `profile` not null. The file it replaces is kept as
`profile.prev.json` unless their tables are the same (upstream `backup_previous`).

```json
{"version": 2, "plugin": "phase_correction", "saved": "2026-12-08 01:24:11", "harmonics": [1, 2, 4],
 "calibration": "20261208-011209",
 "steppers": {"stepper_x": {"fingerprint": {...}, "calibrated": "2026-12-08 01:17:58", "adopted": null,
                            "tables": {"pos": {"1": [[39.0, 0.0024, -2.4088], ...], "2": [...], "4": [...]},
                                       "neg": {...}},
                            "model": "table", "source": "20261208-011209"}}}
```

A table is up to 16 `[speed mm/s, magnitude rad, phase rad]` points with ascending speeds, interpolated linearly in
magnitude and phase and held at both ends. Per motor and direction, the sum over harmonics of each table's largest
magnitude is at most `MAX_TOTAL_MAG` 0.195 rad, the sum of h × that is at most `MONOTONIC_LIMIT` 0.9, and the summed
speed slope is at most `MAX_SPEED_SLOPE` 0.1 rad per mm/s. The shift in mm the filter adds at signed motor speed `v`
and electrical angle `θ` is upstream's `phase_sk.c`:

```
shift = gain(|v|) × Σ_h Σ_d w_d(v) × (mag_h,d(|v|) / k) × sin(h·θ + pha_h,d(|v|)),   k = 2π / period_mm
```

with the fade-in, fade-out and direction blend of `speed_params`. `testdata/shift_vectors.json` holds profiles,
speeds and angles with the expected shift, for the C filter's and the UI's tests.

## Calibration report (`results_dir/calibration-<session>.json`)

```json
{"format": "vo-phase-correction-calibration", "version": 1, "source": "valve-oil",
 "session": "20261208-011209", "finished": "2026-12-08T00:24:11Z",
 "harmonics": [1, 2, 4], "center": [162.0, 162.0], "accel": 4000.0, "accel_rate": 1598.5,
 "profile": "profile.json", "summary": ["..."], "warnings": ["..."], "meta": {...},
 "motors": {"stepper_x": {...}}, "runs": [...]}
```

`source` is `upstream` in a report converted from klipper-phase-correction's (`scripts/phase_correction_convert.py`).
`profile` is the profile's file name when this calibration wrote it, else null. `warnings` are the lines of `summary`
that warn. Per motor:

| Field | Meaning |
|---|---|
| `period_mm`, `u`, `fingerprint` | from the setup |
| `accel` | the stroke acceleration used, motor mm/s² |
| `speeds` | the measured speeds, ascending |
| `skipped` | `[{"speed", "reason"}]`, the speeds not measured, such as lacking room |
| `kept_previous` | true when nothing usable was measured and the motor kept its previous tables |
| `points` | one per speed, direction and harmonic, below |
| `curve` | per speed: `{"speed", "off_um", "on_um", "change"}`, before and after over the harmonics (RSS) and both directions (RMS), with skipped points unchanged (upstream `calibration_curve`) |
| `summary` | the headline (upstream `calibration_summary`): `change` (fraction, −0.89 is 89 % less), `off_um` and `on_um` averaged over log speed, `lo` and `hi` speeds, `worst` and `best` `{"speed", "change", "off_um", "on_um"}`, `ok`, `n`, `refined`, `skipped`, `skipped_big`. Null without an accepted point. |
| `tables` | the stored tables, `{"pos": {"1": [[v, mag, pha], ...]}, "neg": {...}}`, empty when `kept_previous` |
| `notes` | per table, upstream's note (`table, 9 speeds`) in the same layout |
| `tables_id` | upstream's `tables_id` of `tables`, or null |
| `interval_checks` | `{"intervals": [...], "dips": [...]}`, upstream's warnings on speeds between which the correction is interpolated |
| `axes_check` | upstream's `axes_verdict` over the uncorrected runs, or null |

A point:

| Field | Meaning |
|---|---|
| `speed`, `dir`, `h` | motor speed (mm/s), direction (1 or −1), harmonic |
| `freq_hz` | h × speed / period_mm |
| `before_um`, `after_um` | the harmonic's vibration (peak displacement, µm) without correction, and measured in the point's last run with the kept corrections. For a skipped point that last run held no correction of its own on this harmonic, so `after_um` stays near `before_um`. |
| `before_phasor_um`, `after_phasor_um` | the same as complex displacement `[re, im]` in µm at the motor's angle, for drawing the motion |
| `ok`, `why` | whether a correction was kept, else why not: `weak probe response`, `below noise`, `inconsistent probes`, `correction too large`, `no improvement`, with ` twice` after a retry that failed too |
| `retried`, `refined`, `weak_retry` | re-measured around the other harmonics' corrections, improved by a refine step, measured again with the larger probe on a longer cruise (`true`, `"failed"` or absent) |
| `c` | the kept correction `[re, im]` in rad (`mag·e^{j·pha}`) |
| `d`, `G`, `resid`, `base`, `noise`, `fit_rms` | upstream's lock-in values (acceleration, mm/s²): the uncorrected response, response per rad, residual, the held base, the lock-in noise, and the probe fit's residual |

`runs` holds every run: `{"run", "motor", "speed", "dir", "kind", "cs": {"h": [re, im]}, "z": {"h": [re, im]},
"z3": {"h": [[re, im] per axis x, y, z]}, "noise", "samples", "fs", "t_cruise": [t0, t1], "tx_bytes"}`. `z` is the
lock-in along the motor's direction the decisions used, and `z3` the detrended 3-axis lock-in of every measurable
harmonic (upstream's run log).

## Verification report (`results_dir/verify-<session>.json`)

```json
{"format": "vo-phase-correction-verify", "version": 1, "source": "valve-oil",
 "session": "20261208-012433", "finished": "...", "harmonics": [1, 2, 4], "repeats": 3,
 "arms": ["off", "on"], "reference": "off", "accel_rate": 1598.9, "tables_id": {"stepper_x": "bbc638e333"},
 "summary": ["..."], "warnings": ["..."], "meta": {...},
 "motors": {"stepper_x": {...}}, "link": {...}, "rows": [...]}
```

Per motor:

| Field | Meaning |
|---|---|
| `period_mm`, `speeds`, `skipped` | as in the calibration report |
| `harmonic`, `band` | the comparison of `on` against `off` for the motor harmonics (RSS of their displacement) and for all vibration from 20 Hz to the accelerometer's band (`band_hz`), each below |
| `per_harmonic` | `{"speeds", "harmonics", "arms": {"off": {"1": [µm or null per speed]}, "on": {...}}}`, each harmonic's mean over repeats and directions (upstream `sweep_curves`) |
| `spectra` | `{"edges": [101 Hz edges, log spaced 15–1500], "speeds", "arms": {"off": [[100 bins] per speed], "on": ...}}`, each bin the RMS over the runs of the mean square displacement line amplitude (µm) in it, null where no FFT line falls |
| `unreadable` | `[{"speed", "h", "ref_um", "noise_um"}]`, harmonics the `off` arm doesn't lift above twice the noise |
| `worse` | `[{"speed", "h", "ref_um", "arm_um"}]`, harmonics the correction makes clearly worse |
| `disturbed` | null, or `{"strokes": [[rep, speed, dir, arm, h]], "kept_speeds": [...], "per_arm": {"off": n, "on": n}}`, strokes a bump disturbed, left out with their pairs |
| `axes_check` | as in the calibration report, over the `off` runs |

A comparison (`harmonic` or `band`):

| Field | Meaning |
|---|---|
| `cells` | per speed: `{"speed", "pairs", "blocks", "off_um", "on_um", "change", "ci": [lo, hi]}`. `change` is a fraction and `ci` its 95 % interval over the repeats. A null `change` has no valid pair. |
| `total` | the headline: `{"change", "ci", "off_um", "on_um"}`, vibration averaged over log speed per repeat, then the mean of the log ratio with its interval |
| `overall` | the geometric mean change over speeds and repeats ("typical speed") |
| `worst`, `best` | `{"speed", "change", "off_um", "on_um"}`, the speeds with the least and most improvement |
| `band_hz` | `band` only: `[20, top]` Hz |

`link` is null or per MCU `{"kind", "budget_kBs", "speeds", "kBs", "warn_from"}`, the step data the correction adds
(KB/s) at each speed, when the captures carried `tx_bytes`.

A row (one per run): `{"motor", "rep", "speed", "dir", "arm", "disp_h": {"h": µm}, "noise_h": {"h": µm},
"z_h": {"h": [re, im]}, "phasor_um": {"h": [re, im]}, "disp_harm", "disp_band", "band_hz", "out_of_band": [h],
"tx_bytes", "cs_actual", "stealth", "disturbed"}`. `disturbed` is present only on a disturbed stroke, as its harmonic.

## Checking against upstream

`scripts/phase_correction_reference.py` runs upstream's own Python at the pinned commit and writes `testdata/`:
- `lockin.json`: synthetic captures (from a spec both sides compute) and upstream's lock-in, noise, axes and
  spectrum results
- `plant.json` and `plant_offset.json`: upstream's calibration of a simulated plant (motor error per speed and
  harmonic, a frame response with a resonance, a cross-coupling that makes a retry necessary, seeded noise), its runs
  in order, its points, tables and summary. The second reads the angle half a microstep off.
- `verify_stats.json`: synthetic verification rows and upstream's statistics
- `shift_vectors.json`: profiles, speeds and angles with upstream's `phase_sk.c` shift

```
uv run --with numpy python3 -I scripts/phase_correction_reference.py <upstream checkout at f1fda56>
```

`--check` compares with the committed files instead.

`scripts/phase_correction_simulate.py` is a simulated printer that answers each run with a capture of the same plant.
`installer/tests/interface/test_phase_correction.py` drives whole sessions with it, and run on its own it makes the
Valve Oil UI's fixtures in `ui/src/components/tune/fixtures/phase_correction/`, beside the 2026-12-08 Plus 5 reports
that `scripts/phase_correction_convert.py` converted from upstream's format. `reference.rs` requires lock-in phasors within 1e-9 relative,
the same runs on the plant, tables within 1e-6 rad, and verification statistics within 1e-9.

## Where it differs from upstream

| Change | Upstream | Here |
|---|---|---|
| Electrical angle of a sample | `get_past_mcu_position` per sample, the last emitted step | the commanded trajectory over the cruise, `angle0 + angle_rate·(t − t0)`. The two differ by under half a microstep, a constant phase the probes absorb into G. |
| The cruise's samples | those whose step-derived speed is within 2 % of the speed | those inside the commanded cruise. Both then drop 10 % at each end. |
| Measurable harmonics | from the last capture's sample rate | from `accel_rate` for the whole session, so every invocation replays the same plan |
| Calibration area | axis limits minus `calibration_margin` | also inside the printer's `area` |
| Verification order | Python's `random`, unseeded | splitmix64 from `seed`, or from `/dev/urandom`, so a test can fix it |
| `per_harmonic` | `sweep_curves` only in `SWEEP=` mode, over every stroke | in every report, without the disturbed strokes |
| Who decides and who moves | one process, generators driving Klipper's moves | this program plans each run and Klipper makes it (the design's "Three parts") |
| Modes | `AXES=3d/auto`, `WARM=1`, `SPLIT=1`, `MODEL=static`, `HARMONICS=`, motor groups, IDEX, joint, sweep, extra arms | not ported (the design's non-goals) |
