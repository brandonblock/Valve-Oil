# Design

## Context

Upstream Shake&Tune (Frix-x/klippain-shaketune, main 354ee4b, GPL-3.0) is a Klipper package. Its five commands move the toolhead and record the accelerometer through `AccelQueryHelper`, which keeps every sample as a Python object. A `multiprocessing` writer then zstd-compresses JSON to a `.stdata` file. A forked process imports numpy, scipy and matplotlib and draws PNGs into `config/ShakeTune_results/`.

The printers run one of two Klippers:
- QIDI's Klipper, whose resonance tester predates Klipper's December 2024 rewrite. It has `tester.test`, a `VibrationPulseTest`, and `cmd_M204`. `vo_resonance_sweep` replaces its test with upstream's sweeping test after checking QIDI's code by hash, and provides `run_sweep(printer, test_seq, axis, gcmd)`.
- Valve Oil's Klipper, v0.14, which has `tester.generator`, `tester.executor.run_test(test_seq, axis, gcmd)`, `TestAxis` and `set_max_velocities`.

Both use `lis2dw` on the THR board with `axes_map: y,z,-x`, `accel_per_hz: 150` and CoreXY kinematics. The Max 4's closed-loop X/Y and the Smart 5 have no TMC sections.

`vo-services` is Valve Oil's Rust program, at `/usr/local/lib/valve-oil/vo-services` on the printer (`installer/runtime/vo_services.py`).

## Goals / Non-Goals

**Goals:**
- Upstream's tools, commands and parameters, with upstream's numbers apart from the fixes listed below.
- Nothing heavy in Klipper's process. Streamed samples, analysis in a separate Rust process.
- Results as data Valve Oil UI draws, not images.

**Non-Goals:**
- PNG graphs, upstream's CLI, `.stdata` and CSV import, DangerKlipper, and Z or CoreXZ vibration tests. Valve Oil's printers are CoreXY. The analysis still supports CoreXZ belts where it costs nothing.
- Changing `SHAPER_CALIBRATE` or the existing input shaper card.

## Decisions

### Three parts and their contracts

```
Klipper (vo_shaketune.py)                     vo-services shaketune                     Valve Oil UI
moves + streamed samples ──> <stamp>.vost ──> analyze ──> <stamp>[-<label>].json ──> Calibrate card
          <── waits on the process, prints result.summary to the console
```

#### Capture file (`.vost`, version 1)

The file is written by the Klipper module and read by the analysis. It is a sequence of records. Each record is one line of UTF-8 JSON ending in `\n`, optionally followed by a binary payload:
- First record: `{"format": "vo-shaketune-capture", "version": 1, "tool": <tool>, "created": "<local ISO 8601 time>", "params": {...}}`. `tool` is one of `input_shaper`, `belts`, `vibrations`, `axes_map` or `static_freq`. `params` holds the tool's parameters, listed per tool below.
- Sample records: `{"m": "<measurement name>", "n": <count>}`, followed by `count × 4` little-endian f64 values. Each sample is `time, x, y, z`, with time in Klipper print time (seconds) and acceleration in mm/s². A measurement's samples are the concatenation of its records in file order.
- Last record: `{"end": true}`. A file without it is incomplete, and the analysis refuses it.

Measurement names and `params` per tool:

| tool | measurements | params (beyond `accel_chip`) |
|---|---|---|
| `input_shaper` | one: `X` or `Y` | `axis`, `test_params` (`mode`, `min_freq`, `max_freq`, `accel_per_hz`, `hz_per_sec`, `sweeping_accel`, `sweeping_period`), `scv`, `max_smoothing` (null for none), `max_freq`, `max_scale` |
| `belts` | `A` and `B` (CoreXY), or `CoreXZ_X` and `CoreXZ_Z` | `kinematics`, `test_params`, `max_freq`, `max_scale` |
| `vibrations` | `vib_an<angle>sp<speed>` as upstream, for example `vib_an45_00sp2_00` | `kinematics`, `accel`, `main_angles`, `speeds`, `motors` (below), `max_freq` (upstream's `max_freq_vibrations`, 5 × `max_freq`) |
| `axes_map` | `axesmap_X`, `axesmap_Y`, `axesmap_Z` | `accel`, `current_axes_map` (string or null), `segment_length` |
| `static_freq` | one: `static` | `freq`, `duration`, `accel_per_hz`, `max_freq` |

`motors` is a list of `{"name": "stepper_x", "config": {...}, "registers": {"<register>": {"<field>": value}}}`, as upstream's `Motor`, with `config` holding upstream's fields (`rotation_distance`, `microsteps`, `full_steps_per_rotation`, `run_current`, `hold_current`, `driver`, and the like). It is empty for motors without a TMC section.

#### Analysis command

`vo-services shaketune analyze <capture.vost> <result.json>` does the following:
- lowers its own CPU and I/O priority (nice 19, idle I/O class)
- reads the capture, runs the tool's analysis, and writes the result through a temporary file and a rename
- exits 0 on success
- on failure, writes nothing and exits 1. Its last line on standard error is the message Klipper shows.

It is single-threaded and keeps one measurement's samples in memory at a time, except where an analysis needs two at once, such as belts.

#### Result file (JSON, version 1)

```json
{"format": "vo-shaketune-result", "version": 1, "tool": "belts", "name": "20261206-213000",
 "created": "...", "params": {...the capture's params...},
 "summary": ["Lines Klipper prints to the console"], "warnings": ["..."],
 "data": {...}}
```

`data` holds upstream's `get_plot_data()` for the tool (`computation_results.py`), with these conversions:
- `measurements`, `st_version` and objects that only matplotlib uses are left out
- names stay snake_case as upstream's
- numpy arrays become JSON arrays, and tuples become arrays
- a dict keyed by numbers becomes an array of `[key, value]` pairs
- Klipper's `CalibrationResult` becomes `{"name", "freq", "vals", "vibrs", "smoothing", "score", "max_accel"}`
- `calibration_data` becomes `{"freq_bins", "psd_sum", "psd_x", "psd_y", "psd_z"}`
- a `Motor` becomes the capture's motor object
- `test_params` becomes the capture's object

Frequency series stop at the result's `max_freq`. Floats have 5 significant digits. A spectrogram or other 2-D array has at most 300 × 300 cells, max-pooled where it is larger. A time series, such as an axes map's acceleration, has at most 1000 points per series, keeping each bucket's minimum and maximum. `rust/vo-services/src/shaketune/README.md` lists every field.

### The Klipper module

`installer/klipper/extras/shaketune.py` is installed as `klippy/extras/vo_shaketune.py` and loaded by `[vo_shaketune]` in `vo-macros/shaketune.cfg`. Its options are upstream's that still mean something: `number_of_results_to_keep` (10), `keep_raw_data` (False), `max_freq` (200), `timeout` (600) and `measurements_chunk_size` (accepted, unused). It also takes `analyzer` (the program's path, for tests).

If upstream Shake&Tune is loaded, because the operator installed it again after Valve Oil, `vo_shaketune` registers no commands and logs that upstream Shake&Tune is installed. The next install or update removes it.

Commands are registered at `klippy:connect`. That is the point where `vo_shaketune` can tell whether upstream's `shaketune` object exists. Each command:
1. Checks its requirements: `[resonance_tester]`, an accelerometer, homed axes and the kinematics. It then takes the accelerometer from `ACCEL_CHIP` or the resonance tester's `accel_chip_x`/`accel_chip_y`/`accel_chip`.
2. Saves `max_accel`, `minimum_cruise_ratio` and `square_corner_velocity`, and disables input shaping. It restores all of them in a `finally`.
3. Moves and records. Recording registers its own client on the chip's `batch_bulk` (`add_client`). The client turns each batch into an `array('d')` and writes a record at once. It keeps only samples between the recording's start and end print times, and returns False after the end, which stops the chip. A chip without `batch_bulk` uses `start_internal_client()` instead, and a reactor timer drains its messages to the file every 100 ms.
4. Runs `toolhead.wait_moves()`, writes `{"end": true}`, starts the analysis with `subprocess.Popen` (fork and exec, never `multiprocessing`), and waits with `reactor.pause` in 0.2 s steps up to `timeout`.
5. Prints `summary`. It sets status `printer.vo_shaketune`: `{"active", "tool", "phase": "moving"|"analyzing"|null, "message", "last_result", "last_error"}`. `last_result` is the result's path under the `config` root, for example `vo_shaketune/belts/20261206-213000.json`.
6. Deletes the capture unless `keep_raw_data` is set, and prunes the tool's folder to `number_of_results_to_keep` results.

Resonance moves (input shaper, belts, static frequency) go through the running Klipper's own test code:
- **Valve Oil's Klipper.** `tester.executor.run_test(test_seq, TestAxis(vib_dir=...), gcmd)`. The sequence comes from upstream's generator for the requested range, with v0.14's sweeping parameters from `tester.generator`, or none when `vo_resonance_sweep` turns sweeping off.
- **QIDI's Klipper.** `vo_resonance_sweep.run_sweep` with the same sequence. If `vo_resonance_sweep` didn't recognize QIDI's code, the command refuses, because the toolhead calls it relies on weren't verified.

`run_test` steps through `test_seq` with the acceleration of each segment, and dwells for a segment of zero acceleration, so the toolhead is never set to acceleration 0 (upstream issue 271).

Vibrations and axes map moves are plain `toolhead.move` calls under `SET_VELOCITY_LIMIT`, as upstream, with develop's `MIN_SPEED` for the vibrations profile. Develop's `X_POS` and `Y_POS` place `EXCITATE_AXIS_AT_FREQ`.

`VO_SHAKETUNE_APPLY AXIS=<x|y> SHAPER=<type> FREQ=<hz> [DAMPING=<ratio>]` sets the shaper through `SET_INPUT_SHAPER`, and stores it with `configfile.set` under `[input_shaper]`, as `SHAPER_CALIBRATE` does. The pending-save notice then offers it.

### The analysis is a Rust port

The port lives in `rust/vo-services/src/shaketune/`. It ports:
- Klipper v0.14's `shaper_calibrate.py` (`_psd`, `process_accelerometer_data`, `fit_shaper`, `find_best_shaper`, `_estimate_shaper`, `_estimate_remaining_vibrations`, `_get_shaper_smoothing`, `find_shaper_max_accel`) and `shaper_defs.py`, from this repository's `klipper/klippy/extras/`
- upstream's `common_func.py` (`detect_peaks`, `compute_mechanical_parameters`, `compute_curve_similarity_factor`, `compute_mhi`, ...), `spectrogram.py`, and the five computations

The PSD is Welch's method with `M = 1 << int(fs·0.5 − 1).bit_length()`, a Kaiser window with β = 6, 50% overlap and the mean removed per window. It is scaled by 1/(fs·Σw²), with `[1:-1]` doubled. The FFT is `rustfft`. `np.interp` clamps at both ends.

Parity: `scripts/shaketune_reference.py` runs upstream's computations, with this repository's v0.14 `shaper_calibrate.py`, under `uv run --with numpy --with scipy`, on synthetic captures (sine sums with noise at 3200 Hz). It writes reference JSON to `rust/vo-services/src/shaketune/testdata/`. The Rust tests compare their results with the reference, within 1e-6 relative error for spectra, 0.1 Hz for frequencies, 1e-3 for scores and ratios, and exactly for choices and labels. The exceptions are the fixes below, which tests check against their own expected values.

### Fixes over upstream

| Fix | Source | Where |
|---|---|---|
| Stream samples to the capture file and keep none in Python; no `multiprocessing` fork | PRs 290, K4ution fork; issues 238, 285 | Klipper module |
| No zero acceleration; restore acceleration and shaping in `finally` | issue 271, K4ution fork | Klipper module |
| `MIN_SPEED` for vibrations, `X_POS`/`Y_POS` for excitation | develop / PR 274 | Klipper module |
| Vibrations interpolation vectorized over speeds with linear extrapolation at both ends; a missing speed counts as 0; grid 720 angles × len(speeds)·6 | PR 279 | `vibrations` |
| Belts offset table uses each belt's own peaks | PR 283, caffeineflo fork | `belts` |
| A zero-variance PSD gives similarity null (shown as n/a), not NaN | issue 268 | `belts` |
| MHI's last range is inclusive, so a perfect 0 isn't "Unknown" | survey | `belts` |
| Damping from the half-power points of the power spectrum, at max/2 rather than max/√2 | issue 147 | `compute_mechanical_parameters` |

The damping fix changes the damping ratio that `input_shaper` and `vibrations` report, and with it the shaper scores that use it. Upstream's ratio reads about 36% low (0.64 of the true value for light damping). A test asserts the ratio of a synthetic single-mode response with a known ζ.

### Valve Oil UI

`ui/src/components/tune/ShakeTuneCard.tsx` and charts beside it. The card shows on the Calibrate tab when `resonance_tester` is configured. It does three things:
- **Starting a tool.** It starts a tool with `send()` after `confirm()`, using the tool's main options: axis, frequency range, and for vibrations size, speeds and accel.
- **Running state.** It shows the running state from `printer.vo_shaketune`.
- **Past results.** It lists them with Moonraker's `server.files.get_directory` on `config/vo_shaketune/<tool>` and reads them with `client.fileUrl`. Deleting and downloading work as bed soak runs do.

Charts are SVG like the bed soak charts:
- line charts for spectra and shaper responses
- a heatmap for spectrograms and the vibrations speed × angle map
- a polar chart for angle energy
- a table for shapers and paired peaks

Translations go in all three locales.

### Removing a hand install

The user chose to remove a hand install outright, with nothing kept for uninstall. `installer/runtime/shaketune_takeover.py` runs during install and update after the backup, as a recorded step. It recognizes upstream's install by its link:
- the path is `~/klipper/klippy/extras/shaketune`, a symlink
- the link resolves to a folder with `shaketune.py` and `__init__.py`
- that folder's parent holds upstream's `install.sh` or `.git`

It then removes:
- the link
- each `[update_manager <name>]` section in `moonraker.conf` whose `path` resolves to the checkout
- links in the config folder that lead into the checkout, such as an older install's `K-ShakeTune` folder, and the `[include]` lines that load them
- the operator's `[shaketune]` section, in whichever config file holds it
- the checkout

Results in `config/ShakeTune_results/`, or the section's `result_folder`, stay. Moonraker is restarted when its config changed, as other Moonraker edits are. The backup taken before the step holds the removed config. That backup keeps links in the config folder as links (#531), so it also holds the config folder links the removal takes.

Alternatives considered:
- Keeping the `[shaketune]` section with a compatibility module and restoring the install on uninstall. Dropped at the user's request, since nothing of upstream's install needs keeping.
- Loading upstream's package through the QIDI-extras fallback. Rejected because it keeps every upstream performance problem.

## Risks / Trade-offs

- [An upstream option or macro an operator relies on, like `dpi` or PNG output, does nothing] → The docs list what Valve Oil's Shake&Tune keeps and drops. Results are drawn in Valve Oil UI.
- [The port drifts from upstream's numbers] → Reference tests against upstream's own Python. A later upstream fix is ported the same way.
- [`results` under `config/` are deleted by a QIDI firmware update] → The same is true of bed soak runs today. The firmware update carry change (`keep-operator-config-across-firmware-updates`) skips `vo_*` files and should keep `vo_shaketune/`. That is noted there.
- [No hardware run before merge] → The user runs the tools on the printers. Motion tests are theirs to start.

## Migration Plan

None for existing data. Upstream's `ShakeTune_results/` PNGs stay where they are. The removal of a hand install isn't undone by uninstall.
