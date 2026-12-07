# Shake&Tune analysis

`vo-services shaketune analyze <capture.vost> <result.json>` analyzes what Valve Oil's Klipper module
(`installer/klipper/extras/shaketune.py`) recorded for one of Shake&Tune's tools. It writes the result for Valve Oil UI
and for the module, which prints `summary` to Klipper's console. The design is in
`openspec/changes/add-shaketune/design.md`. In short:
- It runs at nice 19 in the idle I/O class, on one thread, and holds one measurement's samples at a time (both belts
  for a belt comparison).
- It writes the result through `.<name>.tmp` and a rename.
- It exits 0 on success, 1 with the reason as the last line of standard error, or 2 on a wrong command line.
- It refuses a capture without its `{"end": true}` record.

The analysis ports Shake&Tune (Frix-x/klippain-shaketune, main 354ee4b), and Klipper v0.14's `shaper_calibrate.py`
and `shaper_defs.py` from this repository's `klipper/`:

| Module | Ports |
|---|---|
| `capture.rs` | the capture file (`.vost`, version 1) |
| `dsp.rs` | numpy's helpers, Klipper's `_psd` / `calc_freq_response` / `normalize_to_frequencies`, Shake&Tune's `compute_spectrogram` |
| `shaper.rs` | `shaper_defs.py` (with `mathutil.pseudo_inverse` for MZV), `fit_shaper`, `find_best_shaper` |
| `common.rs` | `common_func.py`: `compute_mechanical_parameters`, `detect_peaks`, `identify_low_energy_zones` |
| `input_shaper.rs`, `belts.rs`, `static_freq.rs`, `vibrations.rs`, `axes_map.rs` | the five computations |
| `result.rs` | the result file |

## Checking against upstream

`scripts/shaketune_reference.py` runs upstream's own Python on synthetic recordings, with the fixes below applied, and
writes `testdata/<tool>.json`. Each file holds the recording's spec, upstream's console lines, and its results.
`reference.rs` makes the same samples from the spec and requires two things:
- the same console lines
- the same results within 1e-6 of the largest value in each array

Spectrograms and time series are compared by shape, sum, maximum and sampled cells. The largest deviation seen is
7e-13. To regenerate after a deliberate change:

```
uv run --with 'numpy<2' --with matplotlib --with zstandard python3 scripts/shaketune_reference.py <upstream checkout>
```

`--check` compares with the committed files instead.

## Where it differs from upstream

| Change | Upstream | Here |
|---|---|---|
| Damping ratio (issue 147) | half-power points at max/√2 of the power spectrum, which reads ζ about 36% low | at max/2. A single mode with a known ζ reads within 2%. |
| Belt offset table (PR 283) | Belt A's peaks for both belts | `offsets` from each belt's own peak |
| Flat belt spectrum (issue 268) | NaN similarity | `similarity_factor` and `mhi` null, and the console says n/a |
| MHI 0 | "Unknown mechanical health" | the lowest range includes 0 |
| Vibrations map (PR 279) | per-cell interpolation | one pass per motor, the same values |
| Peak refinement | a peak within `vicinity` of the start looks before index 0 and wraps around | it searches from the start |
| Vibration measurement names | the whole-number part of the angle and speed | the decimal too (`sp12_50` is 12.5 mm/s) |
| Motors' differences | in Python's set order | keys sorted |
| Symmetry from a negative correlation | NaN, printed `nan%` | null, printed n/a |

## Result file

```json
{"format": "vo-shaketune-result", "version": 1, "tool": "input_shaper", "name": "<result file stem>",
 "created": "<the capture's>", "params": {<the capture's>}, "summary": ["console lines"],
 "warnings": ["the warning lines among summary"], "data": {...}}
```

Floats have 5 significant digits. Non-numbers are null. Indices are integers into the arrays named beside them.

### `input_shaper`

| Field | Meaning |
|---|---|
| `axis` | `x` or `y`, from the capture |
| `calibration_data` | `freq_bins` (Hz, up to `max_freq`) and `psd_sum`, `psd_x`, `psd_y`, `psd_z` on them, normalized to frequency as Klipper does |
| `shapers` | each shaper type's fit, in Klipper's order (zv, mzv, ei, 2hump_ei, 3hump_ei): `name`, `freq` (Hz), `vals` (its response on `calibration_data.freq_bins`, 0–1), `vibrs` (remaining vibrations, 0–1), `smoothing`, `score`, `max_accel` (mm/s²) |
| `shaper_table_data` | `shapers` (`type` in capitals, `frequency`, `vibrations` 0–1, `smoothing`, `max_accel`, the same order as `shapers`), `recommendations` (upstream's lines), `damping_ratio` |
| `shaper_choices` | Klipper's choice first, then the performance one if there is one, in capitals |
| `recommended` | `[{"role": "performance" \| "low_vibrations" \| "best", "type": "mzv", "freq": 45.6}]`: what `VO_SHAKETUNE_APPLY` takes |
| `peaks`, `peaks_freqs` | detected peaks as indices into `calibration_data.freq_bins`, and their frequencies |
| `peaks_threshold` | [detection, effect] power levels |
| `fr`, `zeta` | resonant frequency and damping ratio. `zeta` is 0.1 when it can't be estimated. |
| `t`, `bins`, `pdata` | the spectrogram, under upstream's names. `t` holds **frequencies** (Hz, up to `max_freq`), `bins` holds **times** (s), and `pdata[i][j]` is the power at `t[i]` and `bins[j]`. It is max-pooled to at most 300 × 300, with `t` and `bins` the mean of each pooled range. |
| `test_params`, `max_smoothing`, `scv`, `max_freq`, `max_scale` | the test's settings, from the capture |
| `compat` | always false |
| `max_smoothing_computed` | the largest smoothing among `shapers` |

### `belts`

| Field | Meaning |
|---|---|
| `signal1`, `signal2` | each belt: `freqs` (500 points from 0 to `max_freq`), `psd`, `peaks` (indices), `paired_peaks` (shared: `[[[index, freq, psd] of belt 1, [index, freq, psd] of belt 2], ...]`), `unpaired_peaks` (this belt's indices) |
| `signal1_belt`, `signal2_belt` | labels such as `A (axis 1,-1)` |
| `similarity_factor` | 0–100, or null for a flat spectrum or kinematics other than CoreXY/CoreXZ |
| `mhi` | mechanical health text, or null as `similarity_factor` |
| `offsets` | per paired peak: `label` (α, β, …), `frequency_offset` (Hz), `amplitude_offset` (% of the highest power) |
| `kinematics`, `test_params`, `max_freq`, `max_scale` | from the capture |

Paired peak `n` is labeled `label + "1"` on belt 1 and `label + "2"` on belt 2, and unpaired peaks are numbered 1, 2, …
across both belts, as upstream's graph labels them.

### `static_freq`

`freq`, `duration`, `accel_per_hz` from the capture, `max_freq`, and the spectrogram as `t` (frequencies), `bins`
(times) and `pdata`, as for `input_shaper`.

### `vibrations`

| Field | Meaning |
|---|---|
| `all_speeds` | the map's speeds (mm/s): 6 per measured speed, from the lowest to the highest |
| `all_angles` | the map's angles: 720 from 0 to 360° |
| `all_angles_energy` | energy per angle (on `all_angles`), smoothed |
| `spectrogram_data` | the speed × angle energy map, `[angle][speed]`, max-pooled to at most 300 × 300. Its axes are `spectrogram_angles` and `spectrogram_speeds`, each the mean of a pooled range. `all_angles` and `all_speeds` stay whole because the indices below refer to them. |
| `sp_min_energy`, `sp_max_energy`, `sp_variance_energy`, `vibration_metric` | per speed (on `all_speeds`), smoothed |
| `num_peaks`, `vibration_peaks` | speeds to avoid, as indices into `all_speeds` |
| `good_speeds` | `[start, end, mean energy %]` index ranges into `all_speeds`, best first |
| `good_angles` | the same into `all_angles` |
| `symmetry_factor` | 0–100, or null |
| `target_freqs` | frequencies (Hz, up to `max_freq`) of the motor profiles |
| `motor_profiles` | `[[angle, profile on target_freqs], ...]` for the two main angles |
| `global_motor_profile` | their weighted average |
| `motor_fr`, `motor_zeta`, `motor_res_idx` | the motors' main resonance above 30 Hz, its damping ratio, and its index into `target_freqs`. Each can be null. |
| `main_angles` | [45, 135] for CoreXY, [0, 90] for Cartesian and CoreXZ |
| `motors`, `motors_config_differences` | the capture's motors, and the second motor's settings that differ from the first, `{"config": {...}, "registers": {"REG": {...}}}`, or null |
| `kinematics`, `accel`, `max_freq` | from the capture |

### `axes_map`

| Field | Meaning |
|---|---|
| `acceleration_data`, `velocity_data` | per machine axis X, Y, Z: `[time, [x, y, z]]`, low-pass filtered acceleration without gravity (mm/s²) and its velocity (mm/s) in the accelerometer's raw frame. A series over 1000 points is cut to 500 ranges, each as its first and last time with each component's minimum then maximum in it. |
| `gravity`, `noise_level` | mm/s² |
| `quality_status` | `{"status": "ok" \| "warning" \| "error", "messages": [...]}` |
| `peak_velocities_data` | per machine axis, `{"x", "y", "z"}` peak velocities |
| `direction_vectors`, `actual_directions` | per machine axis, the detected unit axis and the measured direction |
| `rotation_matrix`, `euler_angles` | the accelerometer's orientation, and roll/pitch/yaw in degrees |
| `angle_errors`, `confidences` | per machine axis |
| `formatted_direction_vector` | the `axes_map` to configure, such as `y, z, -x`, or `unable to determine correctly!` |
| `accel`, `current_axes_map` | from the capture |
| `extrapolated_axis` | 0–2 for a machine axis with no signal whose direction was inferred, or null |
